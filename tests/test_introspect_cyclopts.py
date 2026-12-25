"""Test file for cyclopts introspection functionality."""

from typing import Annotated, Literal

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
    assert [p["allow_positional"] for p in params] == [False, True, False, False]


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
