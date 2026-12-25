"""Numeric ranges, case-insensitive choices and flag values across the frameworks."""

import argparse
import dataclasses
import enum
from typing import Annotated, ClassVar, Literal

import pytest

from clinspector import get_cmd_info


def _params(instance: object, command: str | None = None) -> dict:
    info = get_cmd_info(instance, command)
    assert info is not None
    return {p.name: p for p in info.params}


def test_click_ranges_choices_and_flag_values():
    click = pytest.importorskip("click")

    @click.command()
    @click.option("--n", type=click.IntRange(0, 10))
    @click.option("--ratio", type=click.FloatRange(0.0, 1.0, min_open=True))
    @click.option("--jobs", type=click.IntRange(min=1, clamp=True))
    @click.option("--fmt", type=click.Choice(["json", "yaml"], case_sensitive=False))
    @click.option("--mode", type=click.Choice(["a", "b"]))
    @click.option("--level", flag_value=3, type=int)
    @click.option("--no-color", "color", flag_value=False, default=True)
    def cmd(**kwargs: object) -> None: ...

    params = _params(cmd)
    n, ratio, jobs = params["n"], params["ratio"], params["jobs"]
    assert (n.min_value, n.max_value, n.min_open, n.max_open) == (0, 10, False, False)
    assert n.clamp is False
    assert (ratio.min_value, ratio.max_value, ratio.min_open) == (0.0, 1.0, True)
    assert (jobs.min_value, jobs.max_value, jobs.clamp) == (1, None, True)
    assert params["fmt"].case_sensitive is False
    assert params["mode"].case_sensitive is True
    assert params["level"].min_value is None
    assert params["level"].flag_value == 3  # noqa: PLR2004
    assert params["color"].flag_value is False


def test_click_string_flag_values():
    click = pytest.importorskip("click")

    @click.command()
    @click.option("--upper", "transform", flag_value="upper")
    @click.option("--lower", "transform", flag_value="lower", default=True)
    def cmd(transform: str) -> None: ...

    info = get_cmd_info(cmd)
    assert info
    assert [p.flag_value for p in info.params if p.name == "transform"] == ["upper", "lower"]


def test_typer_ranges_and_case_insensitive_choices():
    typer = pytest.importorskip("typer")

    class Color(enum.Enum):
        RED = "red"
        BLUE = "blue"

    app = typer.Typer()

    @app.command()
    def main(
        n: Annotated[int, typer.Option(min=0, max=10)] = 1,
        ratio: Annotated[float, typer.Option(min=0.5, clamp=True)] = 1.0,
        color: Annotated[Color, typer.Option(case_sensitive=False)] = Color.RED,
        strict: Color = Color.RED,
        plain: int = 1,
    ) -> None: ...

    params = _params(app)
    assert (params["n"].min_value, params["n"].max_value, params["n"].clamp) == (0, 10, False)
    assert (params["ratio"].min_value, params["ratio"].max_value) == (0.5, None)
    assert params["ratio"].clamp is True
    assert params["plain"].min_value is None
    assert params["plain"].max_value is None
    assert params["color"].case_sensitive is False
    assert params["strict"].case_sensitive is True


def test_cyclopts_number_validator_and_enum_case():
    cyclopts = pytest.importorskip("cyclopts")
    from cyclopts import Parameter, validators

    class Color(enum.Enum):
        RED = "r"
        DARK_BLUE = "b"

    app = cyclopts.App(name="tool")

    @app.default
    def main(
        n: Annotated[int, Parameter(validator=validators.Number(gte=0, lt=10))] = 1,
        ratio: Annotated[float, Parameter(validator=validators.Number(gt=0, lte=1))] = 0.5,
        color: Color = Color.RED,
        lit: Literal["aa", "bb"] = "aa",
    ) -> None: ...

    params = _params(app)
    n, ratio = params["n"], params["ratio"]
    assert (n.min_value, n.min_open, n.max_value, n.max_open) == (0, False, 10, True)
    assert (ratio.min_value, ratio.min_open, ratio.max_value, ratio.max_open) == (0, True, 1, False)
    # cyclopts matches enum names case-insensitively (`--color RED`), Literals exactly
    assert params["color"].case_sensitive is False
    assert params["lit"].case_sensitive is True


def test_argparse_range_choices_case_folding_and_flag_values():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--port", type=int, choices=range(1, 65536))
    parser.add_argument("--even", type=int, choices=range(0, 10, 2))
    parser.add_argument("--fmt", type=str.lower, choices=["json", "yaml"])
    parser.add_argument("--mode", choices=["a", "b"])
    parser.add_argument("--upper", dest="transform", action="store_const", const="upper")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--no-cache", dest="cache", action="store_false")

    params = _params(parser)
    port = params["port"]
    assert (port.min_value, port.max_value, port.choices) == (1, 65535, None)
    assert params["even"].choices == ["0", "2", "4", "6", "8"]
    assert params["even"].min_value is None
    # `type=str.lower` folds the input before the choices are checked
    assert params["fmt"].case_sensitive is False
    assert params["mode"].case_sensitive is True
    assert params["transform"].flag_value == "upper"
    assert params["quiet"].flag_value is True
    assert params["cache"].flag_value is False


def test_param_dict_round_trip_keeps_new_fields():
    from clinspector import Param

    param = Param(name="n", min_value=0, max_value=1.5, max_open=True, clamp=True)
    param.case_sensitive = False
    param.flag_value = "upper"
    assert Param.from_dict(param.to_dict()) == param


def test_flag_value_of_cappa_cleo_and_cyclopts_flags():
    cappa = pytest.importorskip("cappa")
    pytest.importorskip("cleo")
    cyclopts = pytest.importorskip("cyclopts")
    from cleo.application import Application
    from cleo.commands.command import Command
    from cleo.helpers import option

    @cappa.command
    @dataclasses.dataclass
    class CappaTool:
        dry: Annotated[bool, cappa.Arg(long=True)] = False
        color: Annotated[bool, cappa.Arg(long="--color/--no-color")] = False
        verbose: Annotated[int, cappa.Arg(short=True, count=True)] = 0
        name: Annotated[str, cappa.Arg(long=True)] = ""

    class Run(Command):
        name = "run"
        options: ClassVar[list] = [option("dry", flag=True), option("name", flag=False)]

    cleo_app = Application()
    cleo_app.add(Run())
    cyclopts_app = cyclopts.App(name="tool")

    @cyclopts_app.command
    def run(
        *,
        dry: bool = False,
        verbose: Annotated[int, cyclopts.Parameter(name="-v", count=True)] = 0,
        name: str = "",
    ) -> None: ...

    info = get_cmd_info(CappaTool)
    assert info
    flag_values = [(p.opts, p.flag_value) for p in info.params]
    assert flag_values == [
        (["--dry"], True),
        (["--color"], True),
        (["--no-color"], False),
        (["-v"], False),
        (["--name"], False),
    ]
    assert info.build_cli_command({"color": True})[1:] == ["--color"]
    assert info.build_cli_command({"color": False})[1:] == ["--no-color"]
    assert {n: p.flag_value for n, p in _params(cleo_app, "run").items()} == {
        "dry": True,
        "name": False,
    }
    assert {n: p.flag_value for n, p in _params(cyclopts_app, "run").items()} == {
        "dry": True,
        "verbose": False,
        "name": False,
    }
