"""Test file for cyclopts introspection functionality."""

import dataclasses
from typing import Annotated, Any, Literal

import pytest
from rich.console import Console

from clinspector.introspect import get_cmd_info
from clinspector.introspect.introspect_cyclopts import get_info


# Skip all tests if cyclopts is not available
cyclopts = pytest.importorskip("cyclopts")


def test_simple_cyclopts_app():
    """Test introspection of a simple cyclopts app."""
    app = cyclopts.App(name="test-app", help="A test application")

    @app.default
    def main(name: str = "World", count: int = 1, verbose: bool = False):
        """Main command that greets someone."""
        return f"Hello, {name}!" * count

    info = get_info(app)

    assert info.name == "test-app"
    assert info.description == "A test application"
    assert len(info.params) >= 0  # May vary based on cyclopts version
    assert info.callback == main


def test_cyclopts_app_with_subcommands():
    """Test introspection of cyclopts app with subcommands."""
    app = cyclopts.App(name="main-app")

    @app.default
    def main(debug: bool = False):
        """Main command."""
        return "main"

    @app.command
    def subcmd(arg: str, flag: bool = False):
        """A subcommand."""
        return f"subcmd: {arg}"

    info = get_info(app)

    assert info.name == "main-app"
    # Check if subcommand exists (filter out help/version commands)
    actual_subcommands = {
        name: cmd for name, cmd in info.subcommands.items() if not name.startswith("-")
    }
    assert len(actual_subcommands) >= 1
    assert "subcmd" in info.subcommands

    sub_info = info.subcommands["subcmd"]
    assert sub_info.name == "subcmd"
    assert sub_info.callback is not None


def test_get_cmd_info_integration():
    """Test that the main get_cmd_info function works with cyclopts."""
    app = cyclopts.App(name="integration-test")

    @app.default
    def main(value: int = 42):
        """Integration test command."""
        return value

    info = get_cmd_info(app)

    assert info is not None
    assert info.name == "integration-test"


def test_cyclopts_specific_command():
    """Test getting info for a specific subcommand."""
    app = cyclopts.App(name="parent")

    @app.default
    def main():
        """Parent command."""

    @app.command
    def child(param: str):
        """Child command."""
        return param

    # Test getting specific subcommand
    child_info = get_info(app, command="child")
    assert child_info.name == "child"

    # Test via main interface
    child_info2 = get_cmd_info(app, command="child")
    assert child_info2 is not None
    assert child_info2.name == "child"


def test_empty_app():
    """Test introspection of app with no default command."""
    app = cyclopts.App(name="empty")

    info = get_info(app)

    assert info.name == "empty"
    assert len(info.params) == 0
    assert info.callback is None


def test_app_with_complex_parameters():
    """Test app with various parameter types."""
    app = cyclopts.App(name="complex")

    @app.default
    def main(
        required_arg: str,
        optional_str: str = "default",
        flag: bool = False,
        number: int = 42,
    ):
        """Command with various parameter types."""
        return f"{required_arg}-{optional_str}-{flag}-{number}"

    info = get_info(app)
    assert info.name == "complex"
    assert info.callback == main

    params = {p.name: p for p in info.params}
    assert {"required_arg", "optional_str", "flag", "number"} <= set(params)
    assert params["required_arg"].required
    assert params["number"].type == "int"
    assert params["number"].default == 42  # noqa: PLR2004
    assert params["flag"].is_flag
    assert params["flag"].type == "bool"


def test_cyclopts_detection():
    """Test that cyclopts apps are properly detected by the main interface."""
    app = cyclopts.App(name="detection-test")

    @app.default
    def main():
        """Test command."""

    # Should detect as cyclopts app
    info = get_cmd_info(app)
    assert info is not None
    assert info.name == "detection-test"


def test_command_aliases_are_listed_once():
    app = cyclopts.App(name="tool")

    @app.command(name=["build", "b"])
    def build(target: str = "all"):
        """Build things."""

    info = get_info(app)
    assert list(info.subcommands) == ["build"]
    assert info["build"].description == "Build things."
    assert info["build"].aliases == ["b"]
    info = get_cmd_info(app, "b")
    assert info
    assert info.name == "build"


def test_commands_of_flattened_apps():
    app = cyclopts.App(name="tool")
    flat = cyclopts.App(name="flat", help_flags="--hilfe")

    @app.command
    def build(): ...

    @flat.command(name=["inner", "i"])
    def inner(target: str): ...

    app.command(flat, name="*")
    info = get_info(app)
    assert list(info.subcommands) == ["build", "inner"]
    assert info["inner"].full_command == "tool inner"


def test_lazy_command_that_cannot_be_imported(caplog: pytest.LogCaptureFixture):
    app = cyclopts.App(name="tool")

    @app.command
    def build():
        """Build it."""

    app.command("not_installed_module:fn", name=("lazy", "l"))
    info = get_info(app)
    assert list(info.subcommands) == ["build", "lazy"]
    assert info["build"].description == "Build it."
    assert info["lazy"].name == "lazy"
    assert "Could not inspect command 'lazy'" in caplog.text


def test_counting_flags():
    app = cyclopts.App(name="tool")

    @app.default
    def main(
        *,
        verbose: Annotated[int, cyclopts.Parameter(name="-v", count=True)] = 0,
        force: bool = False,
    ): ...

    info = get_info(app)
    assert [p.count for p in info.params] == [True, False]
    assert info.build_cli_command({"verbose": 3}) == ["tool", "-v", "-v", "-v"]


def test_parameters_given_by_position_or_name():
    from clinspector.synthesis.synth_clap import export_manifest

    app = cyclopts.App(name="tool")

    @app.default
    def main(first: int, /, second: int = 0, *rest: int, name: str = ""): ...

    info = get_info(app)
    assert {p.name: p.allow_positional for p in info.params} == {
        "first": False,  # no option at all
        "second": True,
        "rest": False,
        "name": False,
    }
    params = export_manifest(app)["command"]["params"]
    positional = [p["allow_positional"] for p in params if not p["is_eager"]]
    assert positional == [False, True, False, False]


def test_usage_matches_help(capsys: pytest.CaptureFixture[str]):
    app = cyclopts.App(name="tool")
    group = cyclopts.App(name="group")
    app.command(group)

    @group.command
    def build(target_dir: int, *, release: bool = False): ...

    @group.command
    def deploy(
        target: str,
        /,
        stage: Literal["a", "b"] = "a",
        *files: str,
        user: str,
        region: Literal["x", "y"],
    ): ...

    @group.command
    def copy(src: list[str], dst: str = ""): ...

    @group.command(usage="custom usage")
    def custom(): ...

    @app.command
    def plain(): ...

    console = Console(color_system=None)  # also with FORCE_COLOR, like in CI
    for info in get_info(app).walk():
        app.help_print(info.full_path[1:], console=console)
        help_text = " ".join(capsys.readouterr().out.split("\n\n")[0].split())
        assert help_text.removeprefix("Usage: ") == info.usage


def test_description_without_the_parameter_section():
    app = cyclopts.App(name="tool", help="A tool.\n\nWith a long\ntext.")

    @app.command
    def build(target: str):
        """Build it.

        Slowly.

        Parameters
        ----------
        target: str
            What to build.
        """

    @app.command
    def clean(target: str):
        """Clean it.

        Args:
            target: What to clean.
        """

    @app.command
    def undocumented(): ...

    info = get_info(app)
    assert info.description == "A tool.\n\nWith a long\ntext."
    assert info["build"].description == "Build it.\n\nSlowly."
    assert info["build"].params[0].help == "What to build."
    assert info["clean"].description == "Clean it."
    assert info["undocumented"].description == ""


def test_commands_registered_under_another_name():
    from clinspector.synthesis.synth_clap import export_manifest

    app = cyclopts.App(name="tool", result_action="return_value")
    remote = cyclopts.App(name="remote-commands")
    app.command(remote, name="remote")

    @app.command(name="ls")
    def list_items(folder: str) -> str:
        return folder

    @remote.command(name=["add", "new"])
    def add_remote(url: str) -> str:
        return url

    info = get_info(app)
    usages = [c.usage for c in info.walk()]
    assert usages == [
        "tool COMMAND",
        "tool remote COMMAND",
        "tool remote add URL",
        "tool ls FOLDER",
    ]
    assert [c.name for c in info.walk()] == ["tool", "remote", "add", "ls"]
    assert app(info["ls"].build_cli_command({"folder": "x"})[1:]) == "x"
    assert app(info["remote"]["add"].build_cli_command({"url": "y"})[1:]) == "y"
    command = export_manifest(app)["command"]
    assert command["subcommands"]["ls"]["name"] == "ls"


@dataclasses.dataclass
class Host:
    host: str = "localhost"
    size: tuple[int, int] = (1, 1)


@dataclasses.dataclass
class Common:
    debug: bool = False


def _sync_app() -> cyclopts.App:
    app = cyclopts.App(name="tool", result_action="return_value")

    @app.command
    def sync(
        *,
        source: Host = Host(),  # noqa: B008
        target: Host = Host(),  # noqa: B008
        common: Annotated[Common, cyclopts.Parameter(name="*")] = Common(),  # noqa: B008
        tags: list[str] | None = None,
    ) -> tuple[object, ...]:
        return source, target, common, tags

    return app


def test_fields_of_dataclasses_have_the_name_of_their_parameter():
    app = _sync_app()
    info = get_info(app)["sync"]
    assert {p.name: p.opts for p in info.params} == {
        "source.host": ["--source.host"],
        "source.size": ["--source.size"],
        "target.host": ["--target.host"],
        "target.size": ["--target.size"],
        "common.debug": ["--debug"],
        "tags": ["--tags"],
    }
    command = info.build_cli_command({"target.host": "new", "common.debug": True})
    assert app(command[1:]) == (Host(), Host("new"), Common(debug=True), None)


@pytest.mark.parametrize("framework", ["argparse", "click", "typer", "cappa"])
def test_fields_of_dataclasses_in_generated_apps(framework: str):
    """Names with a dot are no identifiers, but the handler gets them."""
    values: dict[str, Any] = {}
    info = get_info(_sync_app())

    def handler(_info: object, args: dict[str, object]) -> None:
        values.update(args)

    argv = ["sync", "--source.host", "a", "--target.host", "b", "--source.size", "3", "4"]
    argv += ["--tags", "x", "--tags", "y"]
    if framework == "argparse":
        from clinspector.synthesis import synth_argparse

        values = vars(synth_argparse.create_parser(info).parse_args(argv))
        del values["command"]
    elif framework == "click":
        pytest.importorskip("click")
        from clinspector.synthesis import synth_click

        synth_click.create_group(info, handler)(argv, standalone_mode=False)
    elif framework == "typer":
        pytest.importorskip("typer")
        from clinspector.synthesis import synth_typer

        synth_typer.create_app(info, handler)(argv, standalone_mode=False)
    else:
        cappa = pytest.importorskip("cappa")
        from clinspector.synthesis import synth_cappa

        cappa.invoke(synth_cappa.create_class(info, handler), argv=argv)
    assert (values["source.host"], values["target.host"]) == ("a", "b")
    assert not values["common.debug"]
    assert list(values["tags"]) == ["x", "y"]
    assert [int(v) for v in values["source.size"]] == [3, 4]
    assert [int(v) for v in values["target.size"]] == [1, 1]


def test_number_of_values():
    app = cyclopts.App(name="tool", result_action="return_value")

    @app.default
    def main(
        point: tuple[int, int],
        /,
        *rest: str,
        size: tuple[int, int] | None = None,
        items: list[tuple[int, str]] | None = None,
        nums: tuple[int, ...] = (),
        tags: Annotated[list[str] | None, cyclopts.Parameter(consume_multiple=True)] = None,
        verbose: Annotated[int, cyclopts.Parameter(count=True)] = 0,
        debug: bool = False,
    ) -> dict[str, object]:
        return {"point": point, "rest": rest, "size": size, "items": items, "nums": nums} | {
            "tags": tags,
            "verbose": verbose,
            "debug": debug,
        }

    info = get_info(app)
    assert {p.name: (p.nargs, p.multiple) for p in info.params} == {
        "point": (2, False),
        "rest": (-1, True),
        "size": (2, False),
        "items": (2, True),
        "nums": (1, True),
        "tags": (-1, True),
        "verbose": (1, False),
        "debug": (1, False),
    }
    args = {
        "point": (1, 2),
        "rest": ("x", "y"),
        "size": (80, 24),
        "items": [(1, "a"), (2, "b")],
        "nums": (3, 4, 5),
        "tags": ["s", "t"],
        "verbose": 2,
        "debug": True,
    }
    assert app(info.build_cli_command(args)[1:]) == args


def test_optional_bool():
    app = cyclopts.App(name="tool", result_action="return_value")

    @app.default
    def main(
        *files: str,
        cache: bool | None = None,
        color: Annotated[bool | None, cyclopts.Parameter(name="--colour")] = None,
    ) -> dict[str, object]:
        return {"files": files, "cache": cache, "color": color}

    info = get_info(app)
    params = {p.name: p for p in info.params}
    assert params["cache"].is_flag
    assert params["color"].is_flag
    assert params["cache"].secondary_opts == ["--no-cache"]
    values = {"files": ["a"], "cache": False, "color": True}
    command = info.build_cli_command(values)  # `--cache False` was `cache=True` and a file
    result = app(command[1:], exit_on_error=False, print_error=False)
    assert result == values | {"files": ("a",)}
