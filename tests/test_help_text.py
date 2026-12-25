"""Tests for parsing raw help text."""

import argparse
import pathlib

import pytest

from clinspector import parse_help_text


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
