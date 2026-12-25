import argparse
from typing import TYPE_CHECKING

from clinspector import get_cmd_info


if TYPE_CHECKING:
    import pytest


def test_parsing_argumentparser(example_argparser: argparse.ArgumentParser):
    info = get_cmd_info(example_argparser)
    assert info
    assert info.description.startswith("Sample program")
    assert info.epilog
    assert not info.usage.startswith("usage:")


def test_argparse_param_names(example_argparser: argparse.ArgumentParser):
    info = get_cmd_info(example_argparser)
    assert info
    params = {p.name: p for p in info.params}
    assert params["input_file"].param_type_name == "argument"
    assert params["input_file"].required
    assert params["number"].param_type_name == "option"
    assert params["number"].opts == ["-n", "--number"]
    assert params["number"].default == 42  # noqa: PLR2004
    assert params["number"].type == "int"
    assert params["enable_feature"].is_flag
    assert params["mode"].choices == ["fast", "slow", "auto"]
    assert params["verbose"].count
    assert params["verbose"].is_flag
    assert params["help"].is_flag


def _parser_with_subcommands() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--color", action=argparse.BooleanOptionalAction)
    parser.add_argument("--secret", help=argparse.SUPPRESS)
    parser.add_argument("--tag", action="append")
    sub = parser.add_subparsers(dest="cmd")
    build = sub.add_parser("build", aliases=["b"], help="Build things")
    build.add_argument("target")
    nested = build.add_subparsers().add_parser("deep", description="Deep command")
    nested.add_argument("--x")
    sub.add_parser("old", deprecated=True)
    return parser


def test_subcommands():
    info = get_cmd_info(_parser_with_subcommands())
    assert info
    assert set(info.subcommands) == {"build", "old"}
    assert info["build"].aliases == ["b"]
    assert info["b"] is info["build"]
    build = info["build"]
    assert build.name == "build"
    assert build.description == "Build things"
    assert build.full_command == "tool build"
    assert info["old"].deprecated
    assert all(p.name != "==SUPPRESS==" for p in info.params + build.params)
    assert build["deep"].description == "Deep command"


def test_special_actions():
    info = get_cmd_info(_parser_with_subcommands())
    assert info
    params = {p.name: p for p in info.params}
    assert params["color"].opts == ["--color"]
    assert params["color"].secondary_opts == ["--no-color"]
    assert params["color"].is_flag
    assert params["secret"].hidden
    assert params["secret"].help is None
    assert params["tag"].multiple


def test_command_lookup():
    parser = _parser_with_subcommands()
    assert get_cmd_info(parser, "build.deep").name == "deep"  # type: ignore[union-attr]
    assert get_cmd_info(parser, "tool").name == "tool"  # type: ignore[union-attr]
    assert get_cmd_info(parser, "missing").name == "tool"  # type: ignore[union-attr]


def test_usage_has_no_color_codes(monkeypatch: pytest.MonkeyPatch):
    # Python 3.14+ colors argparse output on a TTY or with FORCE_COLOR
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    info = get_cmd_info(_parser_with_subcommands())
    assert info
    assert info.usage.startswith("tool [-h]")
    assert "\x1b" not in info.usage
    assert info["build"].usage.startswith("tool build [-h]")


def test_help_format_specifiers_are_expanded():
    parser = argparse.ArgumentParser(
        prog="tool",
        description="%(prog)s does things",
        epilog="See %(prog)s --help",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--size", type=int, default=3, help="size (default: %(default)s), 100%%")
    parser.add_argument("--mode", choices=["a", "b"], help="one of %(choices)s")
    parser.add_argument("--plain", help="no specifiers")
    sub = parser.add_subparsers()
    sub.add_parser("run", help="run %(prog)s")
    info = get_cmd_info(parser)
    assert info
    assert info.description == "tool does things"
    assert info.epilog == "See tool --help"
    params = {p.name: p for p in info.params}
    assert params["size"].help == "size (default: 3), 100%"
    assert params["mode"].help == "one of a, b"
    assert params["plain"].help == "no specifiers"  # formatter_class does not append defaults
    assert info["run"].description.startswith("run ")
    assert "%(" not in info["run"].description


def test_deprecated_param():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--old", deprecated=True)
    parser.add_argument("--new")
    parser.add_argument("target", deprecated=True)
    info = get_cmd_info(parser)
    assert info
    params = {p.name: p for p in info.params}
    assert params["old"].deprecated
    assert params["target"].deprecated
    assert not params["new"].deprecated


def _long_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tool")
    for i in range(12):
        parser.add_argument(f"--option-number-{i}", metavar="VALUE")
    return parser


def test_usage_width_does_not_depend_on_terminal(monkeypatch: pytest.MonkeyPatch):
    usages = []
    for columns in ("40", "300"):
        monkeypatch.setenv("COLUMNS", columns)
        info = get_cmd_info(_long_parser())
        assert info
        usages.append(info.usage)
    assert usages[0] == usages[1]
    assert max(len(line) for line in usages[0].splitlines()) <= 78  # noqa: PLR2004
    assert "\n" in usages[0]


def test_formatter_class_without_width_argument():
    class Formatter(argparse.HelpFormatter):
        def __init__(self, prog: str) -> None:
            super().__init__(prog)

    parser = argparse.ArgumentParser(prog="tool", formatter_class=Formatter)
    parser.add_argument("--name")
    info = get_cmd_info(parser)
    assert info
    assert info.usage == "tool [-h] [--name NAME]"


def test_aliases_of_commands():
    """The root command was returned for an alias, and clapshim rejected it."""
    from clinspector.synthesis.synth_clap import export_manifest

    parser = argparse.ArgumentParser(prog="tool")
    sub = parser.add_subparsers().add_parser("checkout", aliases=["co", "c"])
    sub.add_argument("branch")
    info = get_cmd_info(parser, "co")
    assert info
    assert info.name == "checkout"
    assert info.aliases == ["co", "c"]
    commands = export_manifest(parser)["command"]["subcommands"]
    assert commands["co"] == {**commands["checkout"], "name": "co", "hidden": True}


class _Quiet(argparse.Action):
    def __init__(self, option_strings: list[str], dest: str) -> None:
        super().__init__(option_strings, dest, nargs=0)

    def __call__(self, parser: object, namespace: object, *args: object) -> None:
        setattr(namespace, self.dest, True)


def test_own_action_without_a_value():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--quiet", action=_Quiet)
    info = get_cmd_info(parser)
    assert info
    assert info.params[-1].is_flag
    command = info.build_cli_command({"quiet": True})
    assert command == ["tool", "--quiet"]
    assert parser.parse_args(command[1:]).quiet is True


def test_hidden_commands():
    parser = argparse.ArgumentParser(prog="tool")
    sub = parser.add_subparsers()
    sub.add_parser("build", help="Build it.")
    sub.add_parser("internal", help=argparse.SUPPRESS)
    sub.add_parser("described", help=argparse.SUPPRESS, description="Not for users.")
    info = get_cmd_info(parser)
    assert info
    assert not info["build"].hidden
    assert info["internal"].hidden
    assert info["internal"].description == ""
    assert info["described"].hidden
    assert info["described"].description == "Not for users."
