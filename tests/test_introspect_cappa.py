"""Tests for cappa introspection."""

from dataclasses import dataclass
from typing import Annotated

import pytest

from clinspector import get_cmd_info


cappa = pytest.importorskip("cappa")


@cappa.command(name="sub", help="Sub command.")
@dataclass
class Sub:
    tags: Annotated[list[str], cappa.Arg(long=True, choices=["a", "b"])]
    token: Annotated[str | None, cappa.Arg(long=True, default=cappa.Env("TOKEN"))] = None
    verbose: Annotated[int, cappa.Arg(short=True, count=True)] = 0


@cappa.command(name="tool")
@dataclass
class Tool:
    """Tool command."""

    name: Annotated[str, cappa.Arg(help="A name")]
    count: Annotated[int, cappa.Arg(short="-c", long=True, help="Times")] = 1
    loud: Annotated[bool, cappa.Arg(short=True)] = False
    cmd: cappa.Subcommands[Sub | None] = None


def test_command():
    info = get_cmd_info(Tool)
    assert info
    assert info.name == "tool"
    assert info.description == "Tool command."
    assert set(info.subcommands) == {"sub"}
    assert info.usage == "tool [OPTIONS] NAME COMMAND"


def test_params():
    info = get_cmd_info(Tool)
    assert info
    params = {p.name: p for p in info.params}
    assert set(params) == {"name", "count", "loud"}
    assert params["name"].param_type_name == "argument"
    assert params["name"].required
    assert params["name"].help == "A name"
    assert params["count"].opts == ["-c", "--count"]
    assert params["count"].default == 1
    assert params["count"].type == "int"
    assert params["name"].type == "str"
    assert params["loud"].is_flag
    assert params["loud"].opts == ["-l", "--loud"]


def test_subcommand_params():
    info = get_cmd_info(Tool, "sub")
    assert info
    assert info.full_command == "tool sub"
    params = {p.name: p for p in info.params}
    assert params["tags"].multiple
    assert params["tags"].choices == ["a", "b"]
    assert params["tags"].type == "str"
    assert params["token"].envvar == "TOKEN"
    assert params["verbose"].count


def test_deprecated_param():
    @cappa.command(name="dep")
    @dataclass
    class Dep:
        old: Annotated[str | None, cappa.Arg(long=True, deprecated=True)] = None
        older: Annotated[str | None, cappa.Arg(long=True, deprecated="Use --new.")] = None
        new: Annotated[str | None, cappa.Arg(long=True)] = None

    info = get_cmd_info(Dep)
    assert info
    params = {p.name: p for p in info.params}
    assert params["old"].deprecated is True
    assert params["older"].deprecated is True
    assert params["new"].deprecated is False


def test_num_args():
    """Cappa reports `num_args` as `NumArgs` objects: unbounded positionals are multiple."""

    @cappa.command(name="files")
    @dataclass
    class Files:
        paths: Annotated[list[str], cappa.Arg()]
        pair: Annotated[tuple[str, str], cappa.Arg(long=True)] = ("a", "b")
        optional_value = cappa.NumArgs(required=False, default="x")
        level: Annotated[str | None, cappa.Arg(long=True, num_args=optional_value)] = None

    info = get_cmd_info(Files)
    assert info
    params = {p.name: p for p in info.params}
    assert params["paths"].nargs == -1
    assert params["paths"].multiple
    assert params["pair"].nargs == 2  # noqa: PLR2004
    assert not params["pair"].multiple
    assert params["level"].nargs == "?"


def test_usage_of_nested_subcommands():
    @cappa.command(name="leaf")
    @dataclass
    class Leaf:
        path: str

    @cappa.command(name="group")
    @dataclass
    class Group:
        cmd: cappa.Subcommands[Leaf]

    @cappa.command(name="root")
    @dataclass
    class Root:
        cmd: cappa.Subcommands[Group]

    info = get_cmd_info(Root)
    assert info
    assert info["group"].usage == "root group COMMAND"
    assert info["group"]["leaf"].usage == "root group leaf PATH"
    assert info["group"]["leaf"].name == "leaf"


@cappa.command(name="checkout", aliases=["co", cappa.Alias("chk", hidden=True)])
@dataclass
class Checkout:
    branch: str


@cappa.command(name="git")
@dataclass
class Git:
    cmd: cappa.Subcommands[Checkout]


def test_command_aliases():
    from clinspector.synthesis.synth_clap import export_manifest

    info = get_cmd_info(Git)
    assert info
    assert info["checkout"].aliases == ["co", "chk"]
    assert get_cmd_info(Git, "co") == info["checkout"]
    # clapshim only accepts the commands that the manifest lists
    commands = export_manifest(Git, name="git")["command"]["subcommands"]
    assert {name: sub["hidden"] for name, sub in commands.items()} == {
        "checkout": False,
        "co": True,
        "chk": True,
    }


def test_option_without_value_is_a_flag():
    @cappa.command(name="tool")
    @dataclass
    class Fmt:
        mode: Annotated[str, cappa.Arg(long="--upper", action=lambda: "upper", num_args=0)] = ""

    info = get_cmd_info(Fmt)
    assert info
    (param,) = info.params
    assert param.is_flag
    assert param.flag_value is None  # only the function knows it
