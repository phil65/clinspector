import os
from typing import TYPE_CHECKING

from clinspector import CommandInfo, Param


if TYPE_CHECKING:
    import pytest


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
    import json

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
    import pytest

    info = CommandInfo(name="tool", callback=lambda x: x * 2)
    assert info.execute_callback(x=2) == 4  # noqa: PLR2004
    with pytest.raises(ValueError, match="has no callback"):
        CommandInfo(name="tool").execute_callback()


def test_execute_cli():
    import sys

    info = CommandInfo(name=sys.executable, params=[Param(name="code", opts=["-c"])])
    result = info.execute_cli({"code": "print('hi')"}, capture_output=True)
    assert result.returncode == 0
    assert result.stdout.strip() == "hi"


def test_execute_cli_env_extends_environment(monkeypatch: pytest.MonkeyPatch):
    import sys

    monkeypatch.setenv("CLINSPECTOR_INHERITED", "kept")
    code = "import os; print(os.environ['CLINSPECTOR_INHERITED'], os.environ['CLINSPECTOR_SET'])"
    info = CommandInfo(name=sys.executable, params=[Param(name="code", opts=["-c"])])
    result = info.execute_cli({"code": code}, capture_output=True, env={"CLINSPECTOR_SET": "new"})
    assert result.stdout.split() == ["kept", "new"]
    assert "CLINSPECTOR_SET" not in os.environ
