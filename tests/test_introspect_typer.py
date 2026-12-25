"""Tests for typer introspection."""

from typing import Any, Literal

import pytest
import typer

from clinspector.introspect import get_cmd_info
from clinspector.introspect.introspect_typer import get_info


@pytest.fixture
def app() -> typer.Typer:
    app = typer.Typer(name="tool")

    @app.command()
    def greet(
        name: str,
        count: int = 1,
        loud: bool = typer.Option(False, "--loud", "-l", help="Shout."),
        mode: Literal["a", "b"] = "a",
    ) -> None:
        """Greet someone."""

    @app.command(hidden=True, deprecated=True, epilog="Bye!")
    def secret() -> None:
        """Secret command."""

    return app


def test_subcommands(app: typer.Typer) -> None:
    info = get_info(app)
    assert set(info.subcommands) == {"greet", "secret"}
    assert info.subcommands["greet"].description == "Greet someone."


def test_get_single_command(app: typer.Typer) -> None:
    info = get_info(app, command="greet")
    assert info.name == "greet"
    assert info.usage == "tool greet [OPTIONS] {name}"


def test_typer_without_bundled_click(monkeypatch: pytest.MonkeyPatch) -> None:
    """Typer < 0.26 has no `_click` module and builds commands of the click package."""
    import argparse
    import sys

    click = pytest.importorskip("click")
    monkeypatch.setitem(sys.modules, "typer._click", None)
    monkeypatch.delattr(typer, "_click")
    monkeypatch.setattr(typer.main, "get_command", lambda app: click.Command(app.info.name))
    for instance in (
        typer.Typer(name="tool"),
        click.Command("tool"),
        argparse.ArgumentParser(prog="tool"),
    ):
        info = get_cmd_info(instance)
        assert info
        assert info.name == "tool"


def test_params(app: typer.Typer) -> None:
    params = {p.name: p for p in get_info(app, command="greet").params}
    assert set(params) == {"name", "count", "loud", "mode", "help"}

    assert params["name"].param_type_name == "argument"
    assert params["name"].required
    assert params["name"].type == "str"

    assert params["count"].param_type_name == "option"
    assert params["count"].default == 1
    assert params["count"].type == "int"

    assert params["loud"].is_flag
    assert params["loud"].help == "Shout."
    assert set(params["loud"].opts) == {"--loud", "-l"}

    assert params["mode"].choices == ["a", "b"]
    assert params["mode"].type == "choice"
    assert params["loud"].type == "bool"


def test_command_flags(app: typer.Typer) -> None:
    info = get_info(app, command="secret")
    assert info.hidden
    assert info.deprecated
    assert info.epilog == "Bye!"


def test_get_cmd_info_dispatch(app: typer.Typer) -> None:
    info = get_cmd_info(app)
    assert info is not None
    assert set(info.subcommands) == {"greet", "secret"}


def test_usage_without_root_name() -> None:
    app = typer.Typer()  # no name: click leaves the program name empty

    @app.command()
    def first(x: int = 1) -> None: ...

    @app.command()
    def second() -> None: ...

    info = get_info(app)
    assert info.usage == "[OPTIONS] COMMAND [ARGS]..."
    assert info["first"].usage == "first [OPTIONS]"


def test_get_cmd_info_accepts_command_built_by_typer(app: typer.Typer) -> None:
    # typer bundles its own click: its commands are no `click.Command`
    from typer.main import get_command

    info = get_cmd_info(get_command(app))
    assert info is not None
    assert info == get_cmd_info(app)
    assert get_cmd_info(get_command(app), command="greet") == get_cmd_info(app, command="greet")


def test_deprecated_param(app: typer.Typer) -> None:
    # typer's bundled click has no parameter deprecation yet; click's attribute is read
    command = typer.main.get_command(app)
    greet = command.commands["greet"]
    loud = next(p for p in greet.params if p.name == "loud")
    loud.deprecated = "Whisper instead."
    params = {p.name: p for p in get_info(command, "greet").params}
    assert params["loud"].deprecated is True
    assert params["count"].deprecated is False


def test_usage_width_does_not_depend_on_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    app = typer.Typer()

    @app.command()
    def cmd(
        first_long_argument_name: str,
        second_long_argument_name: str,
        third_long_argument_name: str,
        fourth_long_argument_name: str,
    ) -> None:
        """Command."""

    usages = []
    for columns in ("40", "300"):
        monkeypatch.setenv("COLUMNS", columns)
        usages.append(get_info(app).usage)
    assert usages[0] == usages[1]
    assert max(len(line) for line in usages[0].splitlines()) <= 78  # noqa: PLR2004
    assert "\n" in usages[0]


def test_flag_value_of_non_flag_options_is_false(app: typer.Typer) -> None:
    params = {p.name: p for p in get_info(app, "greet").params}
    assert params["count"].flag_value is False
    assert params["name"].flag_value is False
    assert params["loud"].flag_value is True


def test_enum_choices_are_the_values_typer_accepts() -> None:
    import enum

    class Color(enum.StrEnum):
        RED = "red"
        BLUE = "blue"

    class Size(enum.Enum):
        SMALL = 1
        LARGE = 2

    enum_app = typer.Typer()

    @enum_app.command()
    def paint(color: Color = Color.RED, size: Size = Size.SMALL) -> None:
        """Paint."""

    params = {p.name: p for p in get_info(enum_app).params}
    assert params["color"].choices == ["red", "blue"]  # as in `--help`: <red|blue>
    assert params["size"].choices == ["1", "2"]


def test_context_settings() -> None:
    settings = {"help_option_names": ["-h", "--help"], "auto_envvar_prefix": "MY_APP"}
    app = typer.Typer(name="tool", context_settings=settings)
    app.callback()(lambda: None)

    @app.command()
    def run(name: str = "") -> None: ...

    command = typer.main.get_command(app)
    params = {p.name: p for p in get_info(command, command="run").params}
    assert params["name"].envvar == "MY_APP_RUN_NAME"
    assert set(params["help"].opts) == {"-h", "--help"}
    assert params["help"].envvar is None
    # typer keeps the help option it creates first: the app has to work like before
    assert command(["run", "-h"], standalone_mode=False) == 0


def test_registered_names_in_usage() -> None:
    app = typer.Typer(name="tool")

    @app.callback()
    def main(repo: str) -> None: ...

    @app.command("Push")
    def push(remote: str) -> None: ...

    info = get_info(app, command="Push")
    assert info.name == "Push"
    assert info.usage == "tool {repo} Push [OPTIONS] {remote}"


def test_lazy_group() -> None:
    class LazyGroup(typer.core.TyperGroup):
        def list_commands(self, ctx: Any) -> list[str]:
            return [*super().list_commands(ctx), "lazy"]

        def get_command(self, ctx: Any, cmd_name: str) -> Any:
            if cmd_name == "lazy":
                return typer.core.TyperCommand("lazy", help="Loaded.")
            return super().get_command(ctx, cmd_name)

    app = typer.Typer(name="tool", cls=LazyGroup)
    app.callback()(lambda: None)
    app.command("eager")(lambda: None)
    info = get_info(app)
    assert list(info.subcommands) == ["eager", "lazy"]
    assert info["lazy"].description == "Loaded."


def test_description_ends_at_the_form_feed() -> None:
    app = typer.Typer()
    app.command(help="Do it.\n\f\nInternal notes.")(lambda: None)
    assert get_info(app).description == "Do it."
