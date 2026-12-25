import argparse
import dataclasses
import datetime as dt
import decimal
import enum
import json
import os
import pathlib
import sys
from typing import Annotated

import pytest

from clinspector import CommandInfo, Param, get_cmd_info, parse_help_text


def _info() -> CommandInfo:
    params = [
        Param(name="target", param_type_name="argument"),
        Param(name="tag", opts=["-t", "--tag"], multiple=True),
        Param(name="verbose", opts=["-v"], is_flag=True, count=True),
        Param(name="color", opts=["--color"], secondary_opts=["--no-color"], is_flag=True),
        Param(name="dry_run", opts=["--dry-run"], is_flag=True),
        Param(name="mode", opts=["--mode"]),
        Param(name="old", opts=["--old"], deprecated=True),
    ]
    sub = CommandInfo(name="build", params=params)
    return CommandInfo(name="tool", subcommands={"build": sub})


def test_full_path():
    info = _info()
    assert info["build"].full_path == ["tool", "build"]
    assert info.subcommands["build"].full_command == "tool build"


def test_build_cli_command():
    build = _info()["build"]
    args = {
        "target": "x",
        "tag": ["a", "b"],
        "verbose": 2,
        "color": False,
        "dry_run": False,
        "mode": "fast",
    }
    assert build.build_cli_command(args) == [
        *("tool", "build"),
        *("-t", "a", "-t", "b"),
        *("-v", "-v"),
        "--no-color",
        *("--mode", "fast"),
        "x",
    ]
    assert build.build_cli_command({"verbose": True, "dry_run": True}) == [
        *("tool", "build", "-v", "--dry-run"),
    ]
    assert build.build_cli_command() == ["tool", "build"]


def test_to_dict_roundtrip():
    info = _info()
    info.callback = print
    data = info.to_dict()
    assert "callback" not in data
    json.dumps(data)  # serializable
    restored = CommandInfo.from_dict(data)
    assert restored == info  # callbacks and parent links are not compared
    assert restored["build"].full_command == "tool build"
    assert restored["build"].params[1].multiple
    assert restored["build"].params[-1].deprecated


@pytest.mark.parametrize(
    ("default", "expected"),
    [
        (pathlib.PurePosixPath("a/b"), "a/b"),
        (dt.date(2026, 1, 2), "2026-01-02"),
        (decimal.Decimal("1.50"), "1.50"),
        ((1, "a", None), [1, "a", None]),
        ({"b", "a"}, ["a", "b"]),
        ({"x": [pathlib.PurePosixPath("c")]}, {"x": ["c"]}),
        (float("-inf"), "-inf"),
        (lambda: "computed", None),
        (sys.stdin, None),  # `to_dict()` failed: can't be copied
    ],
)
def test_defaults_in_to_dict_are_json(default: object, expected: object):
    info = CommandInfo(name="tool", params=[Param(name="x", opts=["--x"], default=default)])
    data = json.loads(json.dumps(info.to_dict(), allow_nan=False))
    assert CommandInfo.from_dict(data).params[0].default == expected


def test_enum_members_in_to_dict_are_their_values():
    param = Param(name="x", opts=["--x"], default=[Color.RED], flag_value=Color.BLUE)
    data = json.loads(json.dumps(param.to_dict()))
    assert (data["default"], data["flag_value"]) == (["red"], "blue")


def test_param_from_dict_without_deprecated():
    data = Param(name="x", opts=["--x"], deprecated=True).to_dict()
    assert data["deprecated"] is True
    del data["deprecated"]  # dicts written before the field existed
    assert Param.from_dict(data).deprecated is False


def test_walk():
    assert [c.full_command for c in _info().walk()] == ["tool", "tool build"]


def test_param_from_dict_ignores_unknown_keys():
    param = Param.from_dict({"name": "x", "opts": ["--x"], "unknown": 1})
    assert param.name == "x"
    assert param.is_option


def test_execute_callback():
    info = CommandInfo(name="tool", callback=lambda x: x * 2)
    assert info.execute_callback(x=2) == 4  # noqa: PLR2004
    with pytest.raises(ValueError, match="has no callback"):
        CommandInfo(name="tool").execute_callback()


def test_execute_cli():
    info = CommandInfo(name=sys.executable, params=[Param(name="code", opts=["-c"])])
    result = info.execute_cli({"code": "print('hi')"}, capture_output=True)
    assert result.returncode == 0
    assert result.stdout.strip() == "hi"


def test_execute_cli_env_extends_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CLINSPECTOR_INHERITED", "kept")
    code = "import os; print(os.environ['CLINSPECTOR_INHERITED'], os.environ['CLINSPECTOR_SET'])"
    info = CommandInfo(name=sys.executable, params=[Param(name="code", opts=["-c"])])
    result = info.execute_cli({"code": code}, capture_output=True, env={"CLINSPECTOR_SET": "new"})
    assert result.stdout.split() == ["kept", "new"]
    assert "CLINSPECTOR_SET" not in os.environ


def test_command_line_of_click_and_typer_arguments():
    click = pytest.importorskip("click")
    typer = pytest.importorskip("typer")

    @click.group()
    def tool() -> None: ...

    @tool.command()
    @click.argument("src")
    @click.argument("rest", nargs=-1)
    def rm(src: str, rest: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
        return src, rest

    app = typer.Typer(name="tool")
    app.command()(lambda: None)

    @app.command("rm")
    def typer_rm(src: str) -> str:
        return src

    info = get_cmd_info(tool, "rm")
    assert info
    command = info.build_cli_command({"src": "a.txt", "rest": ["b", "c"]})
    assert command == ["tool", "rm", "a.txt", "b", "c"]
    assert tool(command[1:], standalone_mode=False) == ("a.txt", ("b", "c"))
    info = get_cmd_info(app, "rm")
    assert info
    assert info.build_cli_command({"src": "a.txt"}) == ["tool", "rm", "a.txt"]


def test_click_options_with_several_values():
    click = pytest.importorskip("click")

    @click.command("tool")
    @click.argument("rest", nargs=-1)
    @click.option("--pair", nargs=2)
    @click.option("--point", nargs=2, type=int, multiple=True)
    @click.option("--tag", multiple=True)
    def cli(**kwargs: object) -> dict[str, object]:
        return kwargs

    info = get_cmd_info(cli)
    assert info
    args = {
        "rest": ("a", "b"),
        "pair": ("x", "y"),
        "point": ((1, 2), (3, 4)),
        "tag": ("s", "t"),
    }
    command = info.build_cli_command(args)
    assert command[:4] == ["tool", "--pair", "x", "y"]
    assert command[-2:] == ["a", "b"]
    assert cli(command[1:], standalone_mode=False) == args


def test_argparse_options_with_several_values():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("target")
    parser.add_argument("--files", nargs="+")
    parser.add_argument("--pair", nargs=2)
    parser.add_argument("--more", nargs="*", action="append")
    parser.add_argument("--mode", nargs="?")
    info = get_cmd_info(parser)
    assert info
    args = {
        "target": "x",
        "files": ["a", "b"],
        "pair": ["c", "d"],
        "more": [["e", "f"], ["g"]],
        "mode": "fast",
    }
    command = info.build_cli_command(args)
    # `--files` would take the argument too, if it followed without the `--`
    assert command[-2:] == ["--", "x"]
    assert vars(parser.parse_args(command[1:])) == args
    # nothing to separate
    assert info.build_cli_command({"target": "x", "mode": "a"}) == ["tool", "--mode", "a", "x"]
    assert info.build_cli_command({"files": ["a"]}) == ["tool", "--files", "a"]
    assert info.build_cli_command({"files": []}) == ["tool"]


def test_cappa_options_with_several_values():
    cappa = pytest.importorskip("cappa")

    @dataclasses.dataclass
    class Tool:
        target: str
        files: Annotated[list[str], cappa.Arg(long=True, num_args=-1)]
        pair: Annotated[tuple[str, str], cappa.Arg(long=True)]

    info = get_cmd_info(cappa.command(Tool))
    assert info
    command = info.build_cli_command({"target": "x", "files": ["a", "b"], "pair": ("c", "d")})
    assert cappa.parse(Tool, argv=command[1:]) == Tool("x", ["a", "b"], ("c", "d"))


def test_flags_are_given_for_the_value_they_store():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--no-cache", dest="cache", action="store_false")
    parser.add_argument("--fast", dest="level", action="store_const", const=3)
    parser.add_argument("--on", dest="mode", action="store_true")
    parser.add_argument("--off", dest="mode", action="store_false")
    parser.add_argument("--a", dest="letters", action="append_const", const="a")
    parser.add_argument("--b", dest="letters", action="append_const", const="b")
    info = get_cmd_info(parser)
    assert info
    assert info.build_cli_command({"cache": False}) == ["tool", "--no-cache"]
    assert info.build_cli_command({"cache": True}) == ["tool"]
    assert info.build_cli_command({"level": 3}) == ["tool", "--fast"]
    assert info.build_cli_command({"level": True}) == ["tool", "--fast"]
    assert info.build_cli_command({"level": 1}) == ["tool"]
    assert info.build_cli_command({"mode": True}) == ["tool", "--on"]
    assert info.build_cli_command({"mode": False}) == ["tool", "--off"]
    assert info.build_cli_command({"letters": ["b"]}) == ["tool", "--b"]


def test_click_feature_switches():
    click = pytest.importorskip("click")

    @click.command("tool")
    @click.option("--upper", "case", flag_value="upper")
    @click.option("--lower", "case", flag_value="lower")
    def cli(case: str) -> None: ...

    info = get_cmd_info(cli)
    assert info
    assert info.build_cli_command({"case": "upper"}) == ["tool", "--upper"]
    assert info.build_cli_command({"case": "lower"}) == ["tool", "--lower"]


class Color(enum.Enum):
    RED = "red"
    BLUE = "blue"


def test_click_flags_with_a_converted_value():
    """The callback gets `8`, not the `"8"` of `flag_value`."""
    click = pytest.importorskip("click")

    @click.command("tool")
    @click.option("--max", "jobs", flag_value="8", type=int)
    @click.option("--here", "folder", flag_value=".", type=click.Path(path_type=pathlib.Path))
    @click.option("--red", "color", flag_value="RED", type=click.Choice(Color))
    @click.option("--blue", "color", flag_value="blue", type=Color)
    def cli(jobs: int, folder: pathlib.Path, color: Color) -> None: ...

    info = get_cmd_info(cli)
    assert info
    assert info.build_cli_command({"jobs": 8}) == ["tool", "--max"]
    assert info.build_cli_command({"jobs": 4}) == ["tool"]
    assert info.build_cli_command({"folder": pathlib.Path()}) == ["tool", "--here"]
    assert info.build_cli_command({"color": Color.RED}) == ["tool", "--red"]
    assert info.build_cli_command({"color": Color.BLUE}) == ["tool", "--blue"]


def test_flag_with_a_negative_form_only():
    param = Param(name="cache", secondary_opts=["--no-cache"], is_flag=True, flag_value=True)
    info = CommandInfo(name="tool", params=[param])
    assert info.build_cli_command({"cache": False}) == ["tool", "--no-cache"]
    assert info.build_cli_command({"cache": True}) == ["tool"]


@pytest.mark.parametrize("command", [["uptime"], ["ls", "-l"], ["--user", "you"]])
def test_options_of_commands_that_forward_a_command_line(command: list[str]):
    """Such commands take everything after their first argument as it is."""
    click = pytest.importorskip("click")

    @click.command("ssh", context_settings={"allow_interspersed_args": False})
    @click.argument("host")
    @click.argument("command", nargs=-1)
    @click.option("--user")
    def ssh(**kwargs: object) -> dict[str, object]:
        return kwargs

    parser = argparse.ArgumentParser(prog="ssh")
    parser.add_argument("host")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    parser.add_argument("--user")
    args = {"host": "web", "command": command, "user": "me"}
    info = get_cmd_info(ssh)
    assert info
    values = ssh(info.build_cli_command(args)[1:], standalone_mode=False)
    assert values == {**args, "command": tuple(command)}
    info = get_cmd_info(parser)
    assert info
    assert vars(parser.parse_args(info.build_cli_command(args)[1:])) == args


def test_command_line_of_an_app_without_a_name():
    typer = pytest.importorskip("typer")
    app = typer.Typer()
    app.command()(lambda: None)

    @app.command()
    def echo(text: str) -> None: ...

    info = get_cmd_info(app)
    assert info
    for command in (info, info["echo"]):
        with pytest.raises(ValueError, match="has no name"):
            command.execute_cli({"text": "hi"})  # would run the system's `echo`
    info.name = "tool"
    assert info["echo"].build_cli_command({"text": "hi"}) == ["tool", "echo", "hi"]


def test_flags_that_store_false():
    click = pytest.importorskip("click")

    @click.command("tool")
    @click.option("--no-color", "color", is_flag=True, flag_value=False, default=None)
    def cli(color: bool | None) -> None: ...

    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--no-color", dest="color", action="store_false", default=None)
    constant = argparse.ArgumentParser(prog="tool")
    constant.add_argument("--no-color", dest="color", action="store_const", const=False)
    for app in (cli, parser, constant):
        info = get_cmd_info(app)
        assert info
        assert info.build_cli_command({"color": False}) == ["tool", "--no-color"]
        assert info.build_cli_command({"color": True}) == ["tool"]
        assert info.build_cli_command({"color": None}) == ["tool"]


def test_flags_whose_value_is_not_known():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--version", action="version", version="1.0")
    info = get_cmd_info(parser)
    assert info
    assert info.params[-1].flag_value is None
    assert info.build_cli_command({"version": True}) == ["tool", "--version"]
    info = parse_help_text("usage: tool\n\noptions:\n  --quiet  no output\n")
    assert info.build_cli_command({"quiet": True}) == ["tool", "--quiet"]
    info = CommandInfo(name="tool", params=[Param(name="x", opts=["--x"], is_flag=True)])
    assert info.build_cli_command({"x": True}) == ["tool", "--x"]
    assert info.build_cli_command({"x": False}) == ["tool"]


class Shade(enum.Enum):
    DARK_RED = "crimson"
    LIGHT_RED = "pink"


def test_enum_members_as_values():
    cappa = pytest.importorskip("cappa")
    click = pytest.importorskip("click")
    cyclopts = pytest.importorskip("cyclopts")
    typer = pytest.importorskip("typer")

    @click.command("tool")
    @click.argument("shades", nargs=-1, type=click.Choice(Shade))
    @click.option("--shade", type=click.Choice(Shade))
    def click_app(**kwargs: object) -> dict[str, object]:
        return kwargs

    typer_app = typer.Typer(name="tool")

    @typer_app.command("tool")
    def run(shades: list[Shade], shade: Annotated[Shade, typer.Option()]) -> dict[str, object]:
        return {"shades": tuple(shades), "shade": shade}

    cyclopts_app = cyclopts.App(name="tool", result_action="return_value")

    @cyclopts_app.default
    def default(*shades: Shade, shade: Shade) -> dict[str, object]:
        return {"shades": shades, "shade": shade}

    @dataclasses.dataclass
    class Tool:
        shades: list[Shade]
        shade: Annotated[Shade, cappa.Arg(long=True)]

    args = {"shades": (Shade.LIGHT_RED, Shade.DARK_RED), "shade": Shade.DARK_RED}

    def command(app: object) -> list[str]:
        info = get_cmd_info(app)
        assert info
        return info.build_cli_command(args)[1:]

    assert click_app(command(click_app), standalone_mode=False) == args
    assert typer_app(command(typer_app), standalone_mode=False) == args
    assert cyclopts_app(command(cyclopts_app)) == args
    expected = Tool(list(args["shades"]), args["shade"])
    assert cappa.parse(Tool, argv=command(cappa.command(Tool))) == expected


def test_enum_members_of_argparse_choices():
    """Argparse compares the converted value, and lists `Shade.DARK_RED` as the choice."""
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--shade", type=lambda s: Shade[s.partition(".")[2]], choices=list(Shade))
    info = get_cmd_info(parser)
    assert info
    command = info.build_cli_command({"shade": Shade.DARK_RED})
    assert command == ["tool", "--shade", "Shade.DARK_RED"]
    assert parser.parse_args(command[1:]).shade is Shade.DARK_RED


def test_argument_after_a_missing_one():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("source", nargs="?")
    parser.add_argument("target", nargs="?")
    info = get_cmd_info(parser)
    assert info
    assert info.build_cli_command({"source": "a", "target": "b"}) == ["tool", "a", "b"]
    assert info.build_cli_command({"source": "a"}) == ["tool", "a"]
    with pytest.raises(ValueError, match="'target' can't be given without 'source'"):
        info.build_cli_command({"target": "out.txt"})
    # argparse and click give the only value to the required argument
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("sources", nargs="*")
    parser.add_argument("target")
    info = get_cmd_info(parser)
    assert info
    for args in ({"target": "x"}, {"sources": [], "target": "x"}):
        assert parser.parse_args(info.build_cli_command(args)[1:]).target == "x"


def test_argument_after_a_missing_cyclopts_parameter():
    cyclopts = pytest.importorskip("cyclopts")
    app = cyclopts.App(name="tool", result_action="return_value")

    @app.default
    def default(level: int = 1, *files: str) -> tuple[object, ...]:
        return level, *files

    info = get_cmd_info(app)
    assert info
    command = info.build_cli_command({"level": 2, "files": ["a", "b"]})
    assert app(command[1:]) == (2, "a", "b")
    with pytest.raises(ValueError, match="'files' can't be given without 'level'"):
        info.build_cli_command({"files": ["a", "b"]})


def test_required_arguments_after_a_missing_one():
    parser = argparse.ArgumentParser("app")
    parser.add_argument("out", nargs="?")
    parser.add_argument("files", nargs="+")
    info = get_cmd_info(parser)
    assert info.build_cli_command({"files": ["a"]}) == ["app", "a"]
    assert info.build_cli_command({"out": "o", "files": ["a", "b"]}) == ["app", "o", "a", "b"]
    assert vars(parser.parse_args(["a", "b"])) == {"out": "a", "files": ["b"]}
    with pytest.raises(ValueError, match="'files' can't be given without 'out'"):
        info.build_cli_command({"files": ["a", "b"]})
