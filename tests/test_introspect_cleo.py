"""Tests for cleo introspection."""

from typing import ClassVar

import pytest

from clinspector import get_cmd_info


pytest.importorskip("cleo")

from cleo.application import Application
from cleo.commands.command import Command
from cleo.helpers import argument, option


class GreetCommand(Command):
    name = "greet"
    description = "Greets someone"
    arguments: ClassVar = [argument("who", description="Who to greet", optional=True)]
    options: ClassVar = [option("yell", "y", description="Yell", flag=True)]

    def handle(self) -> int:
        return 0


class CacheClearCommand(Command):
    name = "cache clear"
    description = "Clear the cache"

    def handle(self) -> int:
        return 0


@pytest.fixture
def app() -> Application:
    app = Application(name="tool")
    app.add(GreetCommand())
    app.add(CacheClearCommand())
    return app


def test_commands(app: Application):
    info = get_cmd_info(app)
    assert info
    assert info.name == "tool"
    assert {"greet", "cache clear"} <= set(info.subcommands)
    assert "list" not in info.subcommands


def test_params(app: Application):
    info = get_cmd_info(app, "greet")
    assert info
    assert info.description == "Greets someone"
    assert info.usage.startswith("greet")
    params = {p.name: p for p in info.params}
    assert params["who"].param_type_name == "argument"
    assert not params["who"].required
    assert params["yell"].opts == ["-y", "--yell"]
    assert params["yell"].is_flag


def test_lookup_with_spaces(app: Application):
    assert get_cmd_info(app, "cache clear").name == "cache clear"  # type: ignore[union-attr]


class DeployCommand(Command):
    name = "deploy"
    aliases: ClassVar = ["dep", "d"]
    description = "Deploys to <info>prod</info>, not to <stage>."
    arguments: ClassVar = [argument("target", description="Where <b>to</>", optional=True)]
    options: ClassVar = [
        option("force", description="Use <fg=red>force</>", flag=True),
        option("broken", description="<fg=rainbow>All</>", flag=True),
    ]

    def handle(self) -> int:
        return 0


def test_aliases_are_skipped(app: Application):
    app.add(DeployCommand())
    info = get_cmd_info(app)
    assert info
    assert [n for n in info.subcommands if n.startswith("d")] == ["deploy"]


def test_style_tags_are_removed(app: Application):
    app.add(DeployCommand())
    info = get_cmd_info(app, "deploy")
    assert info
    assert info.description == "Deploys to prod, not to <stage>."
    params = {p.name: p for p in info.params}
    assert params["target"].help == "Where to"
    assert params["force"].help == "Use force"
    assert params["broken"].help == "<fg=rainbow>All</>"  # cleo can't format it either
