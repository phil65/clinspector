"""Command lines for values with a leading dash, parsed back by each framework."""

import argparse
import dataclasses
from typing import TYPE_CHECKING, Annotated, Any, ClassVar

import pytest

from clinspector import get_cmd_info


if TYPE_CHECKING:
    from collections.abc import Callable


def _click_app() -> tuple[Any, Any]:
    click = pytest.importorskip("click")

    @click.group()
    def tool() -> None: ...

    @tool.command()
    @click.argument("target")
    @click.argument("rest", nargs=-1)
    @click.option("-n", "--name")
    @click.option("-s", "short")
    @click.option("--tag", multiple=True)
    @click.option("--force", is_flag=True)
    def run(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    return tool, lambda argv: tool(argv, standalone_mode=False)


def _typer_app() -> tuple[Any, Any]:
    typer = pytest.importorskip("typer")
    app = typer.Typer(name="tool")
    app.callback()(lambda: None)

    @app.command()
    def run(
        target: str,
        rest: Annotated[list[str] | None, typer.Argument()] = None,
        name: Annotated[str, typer.Option("-n", "--name")] = "",
        short: Annotated[str, typer.Option("-s")] = "",
        tag: Annotated[list[str] | None, typer.Option()] = None,
        force: Annotated[bool, typer.Option("--force")] = False,
    ) -> dict[str, Any]:
        return {"target": target, "rest": rest, "name": name, "short": short, "tag": tag}

    return app, lambda argv: app(argv, standalone_mode=False)


def _argparse_app() -> tuple[Any, Any]:
    parser = argparse.ArgumentParser(prog="tool")
    run = parser.add_subparsers().add_parser("run")
    run.add_argument("target")
    run.add_argument("rest", nargs="*")
    run.add_argument("-n", "--name")
    run.add_argument("-s", dest="short")
    run.add_argument("--tag", action="append")
    run.add_argument("--force", action="store_true")
    return parser, lambda argv: vars(parser.parse_args(argv))


def _cappa_app() -> tuple[Any, Any]:
    cappa = pytest.importorskip("cappa")

    @dataclasses.dataclass
    class Run:
        target: str
        rest: list[str]
        name: Annotated[str, cappa.Arg(short="-n", long="--name")] = ""
        short: Annotated[str, cappa.Arg(short="-s")] = ""
        tag: Annotated[list[str], cappa.Arg(long=True)] = dataclasses.field(default_factory=list)
        force: Annotated[bool, cappa.Arg(long=True)] = False

    @dataclasses.dataclass
    class Tool:
        command: Annotated[Run, cappa.Subcommand]

    app = cappa.command(Tool)
    return app, lambda argv: vars(cappa.parse(app, argv=argv).command)


def _cleo_app() -> tuple[Any, Any]:
    pytest.importorskip("cleo")
    from cleo.application import Application
    from cleo.commands.command import Command
    from cleo.helpers import argument, option
    from cleo.io.inputs.argv_input import ArgvInput
    from cleo.io.outputs.null_output import NullOutput

    values: dict[str, Any] = {}

    class Run(Command):
        name = "run"
        arguments: ClassVar[list] = [
            argument("target"),
            argument("rest", optional=True, multiple=True),
        ]
        options: ClassVar[list] = [
            option("name", "e", flag=False),  # cleo has its own `-n`
            option("short", "s", flag=False),
            option("tag", flag=False, multiple=True),
            option("force", flag=True),
        ]

        def handle(self) -> int:
            values.update({n: self.argument(n) for n in ("target", "rest")})
            values.update({n: self.option(n) for n in ("name", "short", "tag", "force")})
            return 0

    app = Application("tool")
    app.add(Run())
    app.auto_exits(False)

    def parse(argv: list[str]) -> dict[str, Any]:
        app.run(ArgvInput(["tool", *argv]), NullOutput(), NullOutput())
        return values

    return app, parse


def _cyclopts_app() -> tuple[Any, Any]:
    cyclopts = pytest.importorskip("cyclopts")
    app = cyclopts.App(name="tool", result_action="return_value")

    @app.command
    def run(
        target: str,
        /,
        *rest: str,
        name: Annotated[str, cyclopts.Parameter(name=["-n", "--name"])] = "",
        short: Annotated[str, cyclopts.Parameter(name="-s")] = "",
        tag: Annotated[list[str] | None, cyclopts.Parameter(name="--tag")] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        return {"target": target, "rest": rest, "name": name, "short": short, "tag": tag}

    return app, lambda argv: app(argv, exit_on_error=False)


@pytest.mark.parametrize(
    "create_app",
    [_click_app, _typer_app, _argparse_app, _cappa_app, _cleo_app, _cyclopts_app],
)
def test_values_with_a_leading_dash(create_app: Callable[[], tuple[Any, Any]]):
    app, parse = create_app()
    info = get_cmd_info(app, "run")
    assert info
    args = {
        "target": "-1",
        "rest": ["-draft.txt", "--", "x"],
        "name": "--a=b",
        "short": "-5",
        "tag": ["-x", "y"],
    }
    command = info.build_cli_command(args)
    assert command[-5:] == ["--", "-1", "-draft.txt", "--", "x"]
    values = parse(command[1:])
    assert {k: list(values[k]) if k in ("rest", "tag") else values[k] for k in args} == args
    # without such values, the order of the params is kept
    command = info.build_cli_command({"target": "a", "tag": ["b"]})
    assert command[-4:] == ["run", "a", "--tag", "b"]


def test_values_starting_like_an_option_with_another_prefix():
    parser = argparse.ArgumentParser(prog="tool", prefix_chars="+")
    parser.add_argument("target")
    parser.add_argument("++name")
    info = get_cmd_info(parser)
    assert info
    args = {"target": "+1", "name": "+2"}
    command = info.build_cli_command(args)
    assert command == ["tool", "++name=+2", "--", "+1"]
    assert vars(parser.parse_args(command[1:])) == args


def test_values_with_a_leading_dash_that_cannot_be_passed():
    click = pytest.importorskip("click")

    @click.command("tool")
    @click.option("--color", is_flag=False, flag_value="auto")
    @click.option("-c", "code")
    def cli(**kwargs: Any) -> None: ...

    info = get_cmd_info(cli)
    assert info
    assert info.params[0].value_optional
    assert info.build_cli_command({"color": "red"}) == ["tool", "--color", "red"]
    with pytest.raises(ValueError, match="the value of this option is optional"):
        info.build_cli_command({"color": "-1"})
    with pytest.raises(ValueError, match="no long form"):
        info.build_cli_command({"code": "-a=1"})


def test_argparse_remainder():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--name")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    info = get_cmd_info(parser)
    assert info
    args = {"name": "x", "command": ["ls", "-l", "--name"]}
    command = info.build_cli_command(args)
    assert vars(parser.parse_args(command[1:])) == args
    with pytest.raises(ValueError, match="can't be separated"):
        info.build_cli_command({"command": ["-l"]})


def test_argparse_option_with_any_number_of_values():
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("target")
    parser.add_argument("--nums", nargs="+")
    parser.add_argument("--pair", nargs=2)
    info = get_cmd_info(parser)
    assert info
    args = {"target": "-x", "nums": ["1", "-2.5"], "pair": ["-a", "b"]}
    command = info.build_cli_command(args)
    assert command == ["tool", "--nums", "1", "-2.5", "--pair", "-a", "b", "--", "-x"]
    assert vars(parser.parse_args(command[1:])) == args
    assert info.build_cli_command({"nums": ["-a"]}) == ["tool", "--nums=-a"]
    with pytest.raises(ValueError, match="together with other values"):
        info.build_cli_command({"nums": ["1", "-a"]})
