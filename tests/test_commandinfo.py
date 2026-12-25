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

from clinspector import CommandInfo, Param, get_cmd_info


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
        *("tool", "build", "x"),
        *("-t", "a", "-t", "b"),
        *("-v", "-v"),
        "--no-color",
        *("--mode", "fast"),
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
    assert command[:6] == ["tool", "a", "b", "--pair", "x", "y"]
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
    # nothing to separate: the order of the params is kept
    assert info.build_cli_command({"target": "x", "mode": "a"}) == ["tool", "x", "--mode", "a"]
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
