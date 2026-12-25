"""Tests for click introspection."""

import sys
from typing import TYPE_CHECKING, Any

import pytest

from clinspector import get_cmd_info


if TYPE_CHECKING:
    from pathlib import Path


click = pytest.importorskip("click")


@click.group()
@click.option("-v", "--verbose", count=True, help="Verbosity.")
def cli(verbose: int) -> None:
    """Root command."""


@cli.group()
def grp() -> None:
    """A group."""


@grp.command(hidden=True)
@click.option("--mode", type=click.Choice(["x", "y"]), default="x", envvar=["MODE", "ALT"])
@click.option("--shout/--no-shout", default=False)
@click.argument("files", nargs=-1)
def leaf(mode: str, shout: bool, files: tuple[str, ...]) -> None:
    """A leaf."""


def test_tree():
    info = get_cmd_info(cli)
    assert info
    assert info.name == "cli"
    assert info.description == "Root command."
    assert info.usage == "cli [OPTIONS] COMMAND [ARGS]..."
    assert set(info.subcommands) == {"grp"}
    assert info["grp"]["leaf"].hidden


def test_params():
    info = get_cmd_info(cli, "grp.leaf")
    assert info
    params = {p.name: p for p in info.params}
    assert params["mode"].choices == ["x", "y"]
    assert params["mode"].type == "choice"
    assert params["files"].type == "str"
    assert params["mode"].default == "x"
    assert params["mode"].envvar == "MODE"
    assert params["shout"].secondary_opts == ["--no-shout"]
    assert params["files"].param_type_name == "argument"
    assert params["files"].nargs == -1
    verbose = next(p for p in get_cmd_info(cli).params if p.name == "verbose")  # type: ignore[union-attr]
    assert verbose.count


def test_command_lookup():
    assert get_cmd_info(cli, "grp").name == "grp"  # type: ignore[union-attr]
    assert get_cmd_info(cli, "grp.leaf").name == "leaf"  # type: ignore[union-attr]
    assert get_cmd_info(cli, "cli.grp.leaf").name == "leaf"  # type: ignore[union-attr]
    # unknown commands (e.g. the program name) fall back to the root command
    assert get_cmd_info(cli, "cli").name == "cli"  # type: ignore[union-attr]
    assert get_cmd_info(cli, "nope").name == "cli"  # type: ignore[union-attr]


def test_full_command_and_usage():
    leaf_info = get_cmd_info(cli)["grp"]["leaf"]  # type: ignore[index]
    assert leaf_info.full_command == "cli grp leaf"
    assert leaf_info.usage.startswith("cli grp leaf [OPTIONS]")


def test_plain_command():
    info = get_cmd_info(leaf)
    assert info
    assert info.name == "leaf"
    assert not info.subcommands


def test_type_checking_only_annotation():
    """Callback annotations are never evaluated (PEP 649: TYPE_CHECKING-only names are fine)."""

    @click.command()
    @click.option("--target", type=click.Path())
    def deploy(target: Path | None) -> str:
        return f"deploy {target}"

    info = get_cmd_info(deploy)
    assert info
    target = next(p for p in info.params if p.name == "target")
    assert target.type == "path"
    assert info.execute_callback(target="x") == "deploy x"


def test_usage_without_root_name():
    @click.group(name="")
    def cli() -> None: ...

    @cli.command()
    @click.option("--x")
    def sub(x: str) -> None: ...

    info = get_cmd_info(cli)
    assert info
    assert info.usage == "[OPTIONS] COMMAND [ARGS]..."
    assert info["sub"].usage == "sub [OPTIONS]"


def test_deprecated_param():
    @click.command()
    @click.option("--old", deprecated=True, help="Old.")
    @click.option("--older", deprecated="Use --new.")
    @click.option("--new")
    @click.argument("target", required=False, deprecated=True)
    def cmd(old: str, older: str, new: str, target: str) -> None:
        """Command."""

    info = get_cmd_info(cmd)
    assert info
    params = {p.name: p for p in info.params}
    assert params["old"].deprecated is True
    assert params["older"].deprecated is True  # a message counts as deprecated
    assert params["target"].deprecated is True
    assert params["new"].deprecated is False


def test_usage_width_does_not_depend_on_terminal(monkeypatch: pytest.MonkeyPatch):
    @click.command()
    @click.argument("first_long_argument_name")
    @click.argument("second_long_argument_name")
    @click.argument("third_long_argument_name")
    @click.argument("fourth_long_argument_name")
    def cmd(**kwargs: str) -> None:
        """Command."""

    usages = []
    for columns in ("40", "300"):
        monkeypatch.setenv("COLUMNS", columns)
        info = get_cmd_info(cmd)
        assert info
        usages.append(info.usage)
    assert usages[0] == usages[1]
    assert max(len(line) for line in usages[0].splitlines()) <= 78  # noqa: PLR2004
    assert "\n" in usages[0]


def test_flag_value_of_non_flag_options_is_false():
    @click.command()
    @click.option("--name")
    @click.option("--force", is_flag=True)
    @click.argument("target")
    def cmd(name: str, force: bool, target: str) -> None:
        """Command."""

    info = get_cmd_info(cmd)
    assert info
    params = {p.name: p for p in info.params}
    assert params["name"].flag_value is False
    assert params["target"].flag_value is False
    assert params["force"].flag_value is True


def test_enum_choices_are_the_names_click_accepts():
    import enum

    class Color(enum.Enum):
        RED = "r"
        BLUE = "b"

    @click.command()
    @click.option("--color", type=click.Choice(Color), default=Color.RED)
    def cmd(color: Color) -> None:
        """Command."""

    info = get_cmd_info(cmd)
    assert info
    assert info.params[0].choices == ["RED", "BLUE"]  # as in `--help`: [RED|BLUE]


def test_context_settings():
    from click.testing import CliRunner

    settings = {
        "help_option_names": ["-h", "--help"],
        "auto_envvar_prefix": "MY_APP",
        "max_content_width": 200,
    }

    @click.group(context_settings=settings)
    def tool() -> None: ...

    @tool.command("run-it")
    @click.option("--name")
    @click.option("--mode", envvar="MODE")
    @click.argument("a_long_argument_name")
    @click.argument("another_long_argument_name")
    @click.argument("one_more_long_argument_name")
    def run(**kwargs: str) -> None: ...

    info = get_cmd_info(tool)
    assert info
    params = {p.name: p for p in info["run-it"].params if p.name in ("name", "mode")}
    assert params["name"].envvar == "MY_APP_RUN_IT_NAME"
    assert params["mode"].envvar == "MODE"
    help_params = [p for p in info["run-it"].params if "--help" in p.opts]
    assert [(p.opts, p.envvar) for p in help_params] == [(["-h", "--help"], None)]
    assert "\n" not in info["run-it"].usage  # the width set by the app
    # click keeps the help option it creates first: the app has to work like before
    for args in (["-h"], ["run-it", "-h"]):
        assert CliRunner().invoke(tool, args).exit_code == 0


def test_registered_names_in_usage():
    from click.testing import CliRunner

    @click.group()
    def tool() -> None: ...

    @click.command()
    def list_() -> None: ...

    tool.add_command(list_, "ls")

    @tool.command("MyCmd")
    def my_cmd() -> None: ...

    @tool.group()
    @click.argument("repo")
    def git(repo: str) -> None: ...

    @git.command()
    @click.argument("remote")
    def push(remote: str) -> None: ...

    info = get_cmd_info(tool)
    assert info
    assert info["ls"].build_cli_command() == ["tool", "ls"]
    assert info["git"]["push"].usage == "tool git REPO push [OPTIONS] REMOTE"
    for command, args in (
        (info["ls"], ["ls"]),
        (info["MyCmd"], ["MyCmd"]),
        (info["git"]["push"], ["git", "x", "push"]),
    ):
        assert command.name == args[-1]
        result = CliRunner().invoke(tool, [*args, "--help"], prog_name="tool")
        assert result.output.splitlines()[0] == f"Usage: {command.usage}"


def test_lazy_groups_and_command_collections(caplog: pytest.LogCaptureFixture):
    class LazyGroup(click.Group):
        def list_commands(self, ctx: Any) -> list[str]:
            return [*super().list_commands(ctx), "lazy", "broken", "exits", "unknown"]

        def get_command(self, ctx: Any, cmd_name: str) -> Any:
            if cmd_name == "broken":
                raise ImportError(cmd_name)
            if cmd_name == "exits":
                sys.exit("needs the extra 'x'")
            if cmd_name == "lazy":
                return click.Command("lazy", help="Loaded.")
            return super().get_command(ctx, cmd_name)

    app = LazyGroup("app")
    app.command("second")(lambda: None)
    app.command("first")(lambda: None)
    info = get_cmd_info(app)
    assert info
    # registered commands keep their order
    assert list(info.subcommands) == ["second", "first", "lazy", "broken", "exits"]
    assert info["lazy"].description == "Loaded."
    assert "Could not load subcommand 'broken'" in caplog.text
    assert "Could not load subcommand 'exits'" in caplog.text
    assert get_cmd_info(app, "lazy") == info["lazy"]

    collection = get_cmd_info(click.CommandCollection("all", sources=[cli, app]))
    assert collection
    assert set(collection.subcommands) == {
        "grp",
        "first",
        "second",
        "lazy",
        "broken",
        "exits",
    }


@pytest.mark.parametrize("exits", [False, True])
def test_group_whose_commands_cannot_be_listed(caplog: pytest.LogCaptureFixture, exits: bool):
    class Group(click.Group):
        def list_commands(self, ctx: Any) -> list[str]:
            if exits:
                sys.exit(1)
            return ctx.obj["plugins"]  # only set when the app runs

    app = Group("app")
    app.command("known")(lambda: None)
    info = get_cmd_info(app)
    assert info
    assert list(info.subcommands) == ["known"]
    assert "Could not list the subcommands of 'app'" in caplog.text


def test_description_ends_at_the_form_feed():
    cmd = click.Command("cmd", help="Do it.\n\n\b\na\nb\n\f\nInternal notes.")
    info = get_cmd_info(cmd)
    assert info
    assert info.description == "Do it.\n\na\nb"


@pytest.mark.parametrize("all_names", [True, False])
def test_command_listed_under_another_name(all_names: bool):
    """Such groups list `extensions | ext` as `extensions` (like the Hugging Face CLI)."""

    class Group(click.Group):
        def list_commands(self, ctx: Any) -> list[str]:
            return [name.split(" | ")[0] for name in super().list_commands(ctx) if name != "short"]

        def get_command(self, ctx: Any, cmd_name: str) -> Any:
            if all_names and (command := super().get_command(ctx, cmd_name)):
                return command
            names = {n: c for key, c in self.commands.items() for n in key.split(" | ")}
            return names.get(cmd_name)

    app = Group("tool")
    app.add_command(click.Command("extensions", help="Extensions."), "extensions | ext")
    app.add_command(click.Command("long"))
    app.add_command(app.commands["long"], "short")  # not listed, but it works
    info = get_cmd_info(app)
    assert info
    assert set(info.subcommands) == {"extensions", "long", "short"}
    assert info["extensions"].description == "Extensions."
