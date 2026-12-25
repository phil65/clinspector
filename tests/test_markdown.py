import argparse
import collections
import enum
import io
from typing import Any

import pytest

from clinspector import Param
from clinspector.introspect.markdown import _get_jinja_env, get_cmd_markdown


click = pytest.importorskip("click")
pytest.importorskip("minijinja")


@click.group()
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose output")
def cli(verbose: bool) -> None:
    """Example CLI tool."""


@cli.command()
@click.argument("target")
def build(target: str) -> None:
    """Build the project."""


def test_get_cmd_markdown():
    text = get_cmd_markdown(cli)
    assert "# cli" in text
    assert "Example CLI tool." in text
    assert "`--verbose`, `-v`" in text
    assert "Enable verbose output" in text
    assert "# build" not in text


def test_get_cmd_markdown_with_subcommands():
    text = get_cmd_markdown(cli, include_subcommands=True)
    assert "# build" in text
    assert "Build the project." in text


def test_get_cmd_markdown_single_command():
    text = get_cmd_markdown(cli, "build")
    assert "# build" in text


@cli.group()
def grp() -> None:
    """A group."""


@grp.command()
@click.option("--retries", default=0, help="Retries")
@click.option("--secret", hidden=True, help="Hidden option")
@click.option("--level", type=click.Choice(["a", "b"]), help="Level <name>")
def deep(retries: int, secret: str, level: str) -> None:
    """Deep command."""


@grp.command(hidden=True)
def invisible() -> None:
    """Hidden command."""


def test_get_cmd_markdown_nested():
    text = get_cmd_markdown(cli, include_subcommands=True)
    assert "# deep" in text
    assert "# invisible" not in text


def test_get_cmd_markdown_params():
    text = get_cmd_markdown(cli, "grp.deep")
    assert "**Default:** 0" in text
    assert "Hidden option" not in text
    assert "**Choices:** a, b" in text
    assert "Level <name>" in text  # no HTML escaping


def test_get_cmd_markdown_argument_heading():
    text = get_cmd_markdown(cli, "build")
    assert "### TARGET" in text


def test_get_cmd_markdown_heading_of_negative_flag():
    @click.command()
    @click.option("cache", " /-n", " /--no-cache", default=True)
    def cmd(cache: bool) -> None:
        """Command."""

    text = get_cmd_markdown(cmd)
    assert "### `--no-cache`, `-n`" in text
    assert "CACHE" not in text


def test_get_cmd_markdown_required_multiple_envvar():
    @click.command()
    @click.option("--tag", multiple=True, envvar="APP_TAG", required=True, help="Tags")
    def deploy(tag: tuple[str, ...]) -> None:
        """Deploy app."""

    text = get_cmd_markdown(deploy)
    tag_section = text.split("### `--help`")[0]
    assert "**REQUIRED**" in tag_section
    assert "Environment variable: APP_TAG" in tag_section
    assert "**Multiple values allowed.**" in tag_section
    assert "**Default:**" not in tag_section


def test_get_cmd_markdown_deprecated_param():
    @click.command()
    @click.option("--old", deprecated=True, help="Old option.")
    @click.option("--new", help="New option.")
    def cmd(old: str, new: str) -> None:
        """Command."""

    text = get_cmd_markdown(cmd)
    old_section = text.split("### `--old`")[1].split("###")[0]
    new_section = text.split("### `--new`")[1].split("###")[0]
    assert "**DEPRECATED**" in old_section
    assert "**DEPRECATED**" not in new_section


def test_get_cmd_markdown_param_details_are_separate_paragraphs():
    @click.command()
    @click.option("--force", is_flag=True, default=False, envvar="FORCE", help="Force it.")
    def cmd(force: bool) -> None:
        """Command."""

    text = get_cmd_markdown(cmd)
    lines = ["Environment variable: FORCE", "**Default:** False", "**Flag**", "Force it."]
    assert "\n\n".join(lines) in text


def test_get_cmd_markdown_dynamic_default():
    """A callable default shows as `(dynamic)` (like click's help), not as its repr."""

    @click.command()
    @click.option("--now", default=lambda: "today", help="Date.")
    def cmd(now: str) -> None:
        """Command."""

    text = get_cmd_markdown(cmd)
    assert "**Default:** (dynamic)" in text
    assert "<function" not in text


class Level(enum.Enum):
    LOW = "low"
    VERY_HIGH = "very high"


def test_get_cmd_markdown_enum_defaults():
    """Enum members show as given on the command line (for click, their names)."""
    typer = pytest.importorskip("typer")
    app = typer.Typer()

    @app.command()
    def run(level: Level = Level.LOW, levels: list[Level] = [Level.LOW, Level.VERY_HIGH]) -> None:  # noqa: B006
        """Command."""

    @click.command()
    @click.option("--level", type=click.Choice(Level), default=Level.VERY_HIGH)
    def cmd(level: Level) -> None:
        """Command."""

    text = get_cmd_markdown(app)
    assert "**Default:** low\n" in text
    assert "**Default:** low, very high\n" in text
    assert "**Default:** VERY_HIGH\n" in get_cmd_markdown(cmd)


class Stdin(io.StringIO):
    name = "<stdin>"


def test_get_cmd_markdown_stream_default():
    """The stream was read to its end, which waits forever for `sys.stdin` of a terminal."""
    parser = argparse.ArgumentParser("tool")
    streams = [Stdin("a\nb\n"), io.StringIO("c\n"), Stdin("")]
    for i, stream in enumerate(streams):
        parser.add_argument(f"--in{i}", default=stream)
    sections = get_cmd_markdown(parser).split("###")[-3:]
    assert [stream.read() for stream in streams] == ["a\nb\n", "c\n", ""]
    defaults = ["stdin", "(dynamic)", "stdin"]
    for section, default in zip(sections, defaults):
        assert f"**Default:** {default}\n" in section


@pytest.mark.parametrize("value", [None, "", b"", [], set(), range(0), collections.deque()])
def test_empty_defaults_are_left_out(value: Any):
    text = _get_jinja_env().render_template("param", param=Param(name="x", default=value))
    assert "Default" not in text


@pytest.mark.parametrize("value", [0, False, ["a"], {"a"}, "text"])
def test_other_defaults_are_shown(value: Any):
    text = _get_jinja_env().render_template("param", param=Param(name="x", default=value))
    assert f"**Default:** {value}\n" in text
