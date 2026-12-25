"""Tests for parsing raw help text."""

import argparse
import io
import pathlib
from typing import Annotated, Literal

import pytest
from rich.console import Console

from clinspector import CommandInfo, parse_help_text


RESOURCES = pathlib.Path(__file__).parent / "resources"


def _parse(name: str):
    return parse_help_text((RESOURCES / f"{name}.txt").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("name", "prog", "commands"),
    [
        ("argparse", "program.py", ["run", "test", "deploy"]),
        ("cement", "myapp", ["command1", "command2", "command3"]),
        ("cli_click_typer", "cli.py", ["config", "init", "run", "update"]),
        ("cliff", "cliff-app", ["complete", "help", "list", "show", "create", "delete"]),
        ("docopt", "naval_fate.py", []),
        ("fire", "cli.py", ["run", "test", "config"]),
        ("plac", "plac_example.py", ["add", "subtract", "multiply"]),
        ("rich_click", "rich-app", ["config", "init", "run", "status", "version"]),
    ],
)
def test_program_and_commands(name: str, prog: str, commands: list[str]):
    info = _parse(name)
    assert info.name == prog
    assert list(info.subcommands) == commands
    assert info.usage


def test_argparse_layout():
    info = _parse("argparse")
    assert info.description == "Program description"
    assert info["run"].description == "Run the application"
    params = {p.name: p for p in info.params}
    assert params["verbose"].opts == ["-v", "--verbose"]
    assert params["verbose"].is_flag
    assert params["log"].metavar == "FILE"
    assert params["log"].type == "path"
    assert not params["log"].is_flag


def test_click_layout():
    info = _parse("cli_click_typer")
    assert info.description == "A sample CLI built with Click."
    assert info.epilog == "Run 'cli.py COMMAND --help' for more information on a command."
    assert [p.name for p in info.params] == ["version", "debug", "help"]


def test_choices_and_multiline_help():
    params = {p.name: p for p in _parse("rich_click").params}
    assert params["install_completion"].choices == ["bash", "zsh", "fish", "powershell", "pwsh"]
    assert params["install_completion"].help == "Install completion for the specified shell."
    assert params["style"].choices == ["default", "dark", "light"]
    assert params["no_color"].is_flag  # options from extra sections are included


def test_docopt_layout():
    info = _parse("docopt")
    assert info.description == "Naval Fate."
    assert len(info.usage.splitlines()) == 6  # noqa: PLR2004
    speed = next(p for p in info.params if p.name == "speed")
    assert speed.metavar == "kn"
    assert speed.default == "10"
    assert speed.opts == ["--speed"]


def test_single_space_help():
    log_file = next(p for p in _parse("cliff").params if p.name == "log_file")
    assert log_file.metavar == "LOG_FILE"
    assert log_file.help == "Log output to a file"


def test_plac_layout():
    info = _parse("plac")
    number = next(p for p in info.params if p.name == "number")
    assert number.opts == ["-n", "--number"]
    assert number.type == "int"
    assert number.help == "Base number to operate on"
    assert info["add"].description == "Add two numbers"


def test_real_argparse_help(example_argparser: argparse.ArgumentParser):
    example_argparser.prog = "prog"
    info = parse_help_text(example_argparser.format_help())
    assert info.name == "prog"
    params = {p.name: p for p in info.params}
    assert params["input_file"].param_type_name == "argument"
    assert params["input_file"].help == "Input file to process"
    assert params["number"].opts == ["-n", "--number"]
    assert params["mode"].choices == ["fast", "slow", "auto"]
    assert params["enable_feature"].is_flag


def test_ansi_codes_are_stripped():
    text = (
        "\x1b[1;34musage: \x1b[0m\x1b[1;35mprog\x1b[0m [-h]\n\n"
        "options:\n  \x1b[32m-h\x1b[0m  Help.\n"
    )
    info = parse_help_text(text)
    assert info.name == "prog"
    assert info.params[0].opts == ["-h"]


def test_real_click_help():
    click = pytest.importorskip("click")
    from click.testing import CliRunner

    @click.group()
    @click.option("--name", "-n", help="A name.")
    def cli(name: str) -> None:
        """Root help."""

    @cli.command()
    def sub() -> None:
        """Sub help."""

    output = CliRunner().invoke(cli, ["--help"], prog_name="tool").output
    info = parse_help_text(output)
    assert info.name == "tool"
    assert info.description == "Root help."
    assert info["sub"].description == "Sub help."
    name = next(p for p in info.params if p.name == "name")
    assert name.opts == ["-n", "--name"]
    assert name.metavar == "TEXT"
    assert name.type == "str"


CLAP_HELP = """\
A fast tool

Usage: tool [OPTIONS] <COMMAND>

Commands:
  run   Run a command

Cache options:
  -n, --no-cache               Avoid the cache
      --cache-dir <CACHE_DIR>  Path to the cache directory

Global options:
  -q, --quiet...
          Use quiet output
      --color <COLOR_CHOICE>
          Control the use of color in output
      --offline
          Disable network access
  -h, --help
          Display the concise help for this command
"""


def test_long_only_options_indented_below_short_ones():
    """Clap / GNU indent options without short flag deeper: they are options, too."""
    info = parse_help_text(CLAP_HELP)
    params = {p.name: p for p in info.params}
    assert list(params) == ["no_cache", "cache_dir", "quiet", "color", "offline", "help"]
    assert params["cache_dir"].metavar == "CACHE_DIR"
    assert params["cache_dir"].help == "Path to the cache directory"
    assert params["color"].help == "Control the use of color in output"
    assert params["quiet"].opts == ["-q", "--quiet"]  # `...`: may be repeated
    assert params["quiet"].multiple
    assert list(info.subcommands) == ["run"]


def test_dash_list_in_option_help_is_no_option():
    text = (
        "Usage: tool [OPTIONS]\n\nOptions:\n"
        "  --mode <MODE>\n          Modes:\n          - fast\n          - slow\n"
    )
    params = parse_help_text(text).params
    assert [p.name for p in params] == ["mode"]
    assert params[0].help == "Modes: - fast - slow"


def test_options_of_argument_groups():
    """Argparse prints a section for every group, with the title of the group."""
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--debug", action="store_true", help="debug output")
    network = parser.add_argument_group("network", "How to connect:\n- directly\n- via proxy")
    network.add_argument("--proxy", help="proxy to use")
    parser.add_argument_group("Examples of usage").add_argument("--example")
    params = {p.name: p for p in parse_help_text(parser.format_help()).params}
    assert set(params) == {"help", "debug", "proxy"}
    assert params["debug"].help == "debug output"
    assert params["proxy"].metavar == "PROXY"


def test_wrapped_help_that_starts_with_an_option():
    text = """\
Usage: tool [OPTIONS]

Options:
  --find-links TEXT  Look for archives here.
  --no-index         Ignore the package index (only look at
                     --find-links instead).
  --all              All of them.

GNU options:
  -a, --almost-all
          do not list implied . and ..; not together with
          --all or -A
      --author   with -l, print the author
"""
    info = parse_help_text(text)
    assert [p.opts for p in info.params] == [
        ["--find-links"],
        ["--no-index"],
        ["--all"],
        ["-a", "--almost-all"],
        ["--author"],
    ]
    assert info.params[1].help == ("Ignore the package index (only look at --find-links instead).")
    assert (info.params[3].help or "").endswith("not together with --all or -A")


def test_real_typer_help():
    """Typer prints its sections as panels."""
    typer = pytest.importorskip("typer")
    from typer.testing import CliRunner

    app = typer.Typer(name="tool", help="A tool.", epilog="Made for tests.")

    @app.command()
    def install(
        names: Annotated[list[str], typer.Argument(help="What to install.")],
        index: Annotated[str, typer.Argument(metavar="URL")] = "https://x",
        dev: Annotated[
            bool, typer.Option("--dev", "-D", help="As a dependency for development.")
        ] = False,
        only: Annotated[str, typer.Option("-o", help="Only this.")] = "",
        mode: Literal["fast", "slow"] = "fast",
        num: Annotated[int, typer.Option(min=1, max=5)] = 1,
        color: Annotated[bool, typer.Option("--color/--no-color")] = True,
        tag: Annotated[list[str], typer.Option(help="Tags.")] = ...,
        proxy: Annotated[str, typer.Option(rich_help_panel="Network & co")] = "",
    ) -> None:
        """Install packages."""

    @app.command(rich_help_panel="Other things")
    def clean() -> None:
        """Clean up."""

    def parse(*args: str) -> CommandInfo:
        output = CliRunner().invoke(app, [*args, "--help"], env={"COLUMNS": "80"}).output
        assert "╭─" in output or "┌─" in output  # rich on Windows
        return parse_help_text(output)

    info = parse()
    assert (info.name, info.description, info.epilog) == ("tool", "A tool.", "Made for tests.")
    assert {c.name: c.description for c in info.subcommands.values()} == {
        "install": "Install packages.",
        "clean": "Clean up.",
    }
    params = {p.name: p for p in parse("install").params}
    assert {n: p.opts for n, p in params.items() if p.is_option} == {
        "dev": ["--dev", "-D"],
        "o": ["-o"],
        "mode": ["--mode"],
        "num": ["--num"],
        "color": ["--color", "--no-color"],
        "tag": ["--tag"],
        "help": ["--help"],
        "proxy": ["--proxy"],
    }
    assert {n for n, p in params.items() if p.is_flag} == {"dev", "color", "help"}
    arguments = {n: (p.required, p.nargs) for n, p in params.items() if not p.is_option}
    assert arguments == {"names": (True, -1), "url": (False, 1)}
    assert params["names"].help == "What to install. [required]"
    assert params["o"].help == "Only this."
    assert params["mode"].choices == ["fast", "slow"]
    assert params["num"].type == "int"


def test_real_cyclopts_help():
    cyclopts = pytest.importorskip("cyclopts")
    app = cyclopts.App(name="tool", help="A tool.")

    @app.command
    def build(
        src: str,
        /,
        target: Annotated[str, cyclopts.Parameter(help=f"{'Long ' * 9}text, see --level.")] = "x",
        *,
        flag: bool = False,
        level: int,
    ) -> None:
        """Build it."""

    def parse(*args: str) -> CommandInfo:
        output = io.StringIO()
        app.help_print(args, console=Console(file=output, width=80))
        return parse_help_text(output.getvalue())

    info = parse()
    assert info.description == "A tool."
    assert {c.name: c.description for c in info.subcommands.values()} == {"build": "Build it."}
    params = {p.name: p for p in parse("build").params}
    assert {n: p.opts for n, p in params.items()} == {
        "src": [],
        "target": ["--target"],
        "flag": ["--flag", "--no-flag"],
        "level": ["--level"],
    }
    assert {n for n, p in params.items() if p.is_flag} == {"flag"}
    assert "text, see --level." in (params["target"].help or "")


RICH_CLICK_HELP = """\
 Usage: tool [OPTIONS] COMMAND [ARGS]...

╭─ Options ──────────────────────────────────────────────────────────────────────╮
│    --debug/--no-debug                           Debug mode.                    │
│ *  --name              -n  TEXT                 A name. [required]             │
│    --kind                  [a|b]                                               │
│    --size                  INTEGER RANGE        The size.                      │
│                            [1<=x<=5]                                           │
│                        -x  TEXT                 Not together with              │
│                                                 --name.                        │
╰────────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ─────────────────────────────────────────────────────────────────────╮
│ sub                  HTTP                                                      │
╰────────────────────────────────────────────────────────────────────────────────╯
"""


@pytest.mark.parametrize("corners", ["╭╮╰╯", "┌┐└┘"])
def test_rich_click_panels(corners: str):
    info = parse_help_text(RICH_CLICK_HELP.translate(str.maketrans("╭╮╰╯", corners)))
    params = {p.name: p for p in info.params}
    assert {n: p.opts for n, p in params.items()} == {
        "debug": ["--debug", "--no-debug"],
        "name": ["--name", "-n"],
        "kind": ["--kind"],
        "size": ["--size"],
        "x": ["-x"],
    }
    assert params["name"].metavar == "TEXT"
    assert params["debug"].is_flag
    assert params["kind"].choices == ["a", "b"]
    assert params["x"].help == "Not together with --name."
    assert {c.name: c.description for c in info.subcommands.values()} == {"sub": "HTTP"}


def test_section_of_arguments():
    """Such a section has arguments (clap) or options, depending on the program."""
    info = parse_help_text("Usage: tool <FILE>\n\nArguments:\n  <FILE>  The file\n")
    assert [(p.name, p.help) for p in info.params] == [("file", "The file")]
    info = parse_help_text("Usage: tool\n\nArguments:\n  -v, --verbose  More output\n")
    assert [p.opts for p in info.params] == [["-v", "--verbose"]]


def test_arguments_of_argparse():
    parser = argparse.ArgumentParser(
        prog="tool", formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument("source", help="one file")
    parser.add_argument("point", nargs=2, help="two numbers")
    parser.add_argument("target", nargs="?", default="a (b)", help="where to")
    parser.add_argument("extra", nargs="*", help="more files")
    parser.add_argument("--jobs", type=int, default=4, help="parallel jobs")
    parser.add_argument("--name", required=True, help="a name")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", metavar="target", help="not the argument")
    group.add_argument("--url", help="a URL")
    params = {p.name: p for p in parse_help_text(parser.format_help()).params}
    arguments = {n: (p.required, p.nargs, p.default) for n, p in params.items() if not p.is_option}
    assert arguments == {
        "source": (True, 1, None),
        "point": (True, 2, None),
        "target": (False, 1, "a (b)"),
        "extra": (False, -1, None),
    }
    assert params["jobs"].default == "4"
    assert params["name"].default is None  # `(default: None)`

    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("host", nargs="+")
    info = parse_help_text(parser.format_help())
    assert [(p.required, p.nargs) for p in info.params if not p.is_option] == [(True, -1)]


def test_argparse_remainder():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("host")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    info = parse_help_text(parser.format_help())
    arguments = {p.name: (p.required, p.nargs) for p in info.params if not p.is_option}
    assert arguments == {"host": (True, 1), "command": (False, -1)}


@pytest.mark.parametrize("framework", ["click", "typer"])
def test_arguments_of_the_usage_line(framework: str):
    """Click lists them there only."""
    module = pytest.importorskip(framework)
    testing = pytest.importorskip(f"{framework}.testing")

    def cp(**kwargs: object) -> None: ...

    if framework == "click":
        app = module.Group("tool")
        for name, kwargs in (("args", {"nargs": -1}), ("target", {"default": "."}), ("source", {})):
            cp = module.argument(name, **kwargs)(cp)
    else:
        app = module.Typer(name="tool")
        app.callback()(lambda: None)

        def cp(
            source: str,
            target: Annotated[str, module.Argument()] = ".",
            args: Annotated[list[str], module.Argument()] = [],  # noqa: B006
        ) -> None: ...

    app.command("cp")(cp)

    def parse(*args: str) -> CommandInfo:
        result = testing.CliRunner().invoke(app, [*args, "--help"], prog_name="tool")
        return parse_help_text(result.output)

    params = parse("cp").params
    assert {p.name: (p.required, p.nargs) for p in params if not p.is_option} == {
        "source": (True, 1),
        "target": (False, 1),
        "args": (False, -1),
    }
    info = parse()
    assert list(info.subcommands) == ["cp"]
    assert all(p.is_option for p in info.params)  # not `COMMAND [ARGS]...`


def test_cyclopts_arguments_are_listed_once():
    cyclopts = pytest.importorskip("cyclopts")
    app = cyclopts.App(name="tool")

    @app.default
    def main(first: int, /, target_dir: str, *files: str, name: str = "") -> None: ...

    output = io.StringIO()
    app.help_print([], console=Console(file=output, width=80))
    info = parse_help_text(output.getvalue())
    assert [(p.name, p.is_option, p.required) for p in info.params if p.name != "help"] == [
        ("first", False, True),
        ("files", False, False),
        ("target_dir", True, False),
        ("name", True, False),
    ]


@pytest.mark.parametrize(
    ("usage", "arguments"),
    [
        ("black [OPTIONS] SRC ...", {"src": (True, -1)}),
        ("tool build [OPTIONS] <FILE> [OUT]...", {"file": (True, 1), "out": (False, -1)}),
        ("cargo [OPTIONS] FILE\n       cargo [OPTIONS] -Z X [ARGS]...", {"file": (True, 1)}),
        ("tool [OPTIONS] {a|b}", {}),
    ],
)
def test_usage_lines(usage: str, arguments: dict[str, tuple[bool, int]]):
    params = parse_help_text(f"Usage: {usage}\n\nOptions:\n  --x  An option\n").params
    assert {p.name: (p.required, p.nargs) for p in params if not p.is_option} == arguments


def test_long_options_below_a_padded_short_option() -> None:
    """GNU programs pad short options, so that all long ones are in one column (wget)."""
    text = """Usage: wget [OPTION]... [URL]...

HTTP options:
  -E,  --adjust-extension          save HTML/CSS documents with proper extensions
       --ignore-length             ignore 'Content-Length' header field
       --header=STRING             insert STRING among the headers
  -U,  --user-agent=AGENT          identify as AGENT instead of Wget/VERSION
       --no-cookies                don't use cookies
"""
    params = parse_help_text(text).params
    assert [p.opts for p in params] == [
        ["-E", "--adjust-extension"],
        ["--ignore-length"],
        ["--header"],
        ["-U", "--user-agent"],
        ["--no-cookies"],
    ]
    assert params[0].help == "save HTML/CSS documents with proper extensions"
    assert params[3].metavar == "AGENT"
