"""Tests for cleo introspection."""

from typing import ClassVar

import pytest

from clinspector import CommandInfo, get_cmd_info
from clinspector.synthesis.synth_clap import export_manifest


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


def test_aliases_are_no_commands(app: Application):
    app.add(DeployCommand())
    info = get_cmd_info(app)
    assert info
    assert [n for n in info.subcommands if n.startswith("d")] == ["deploy"]
    assert info["deploy"].aliases == ["dep", "d"]
    assert CommandInfo.from_dict(info.to_dict()) == info


def test_lookup_by_alias(app: Application):
    """The root app was returned for an alias."""
    app.add(DeployCommand())
    info = get_cmd_info(app)
    assert info
    for name in ("deploy", "d", "tool.dep"):
        assert get_cmd_info(app, name) == info["deploy"] == info["d"]
    assert get_cmd_info(app, "unknown") == info


def test_aliases_in_the_manifest(app: Application):
    """Clapshim rejects names that are not in it."""
    app.add(DeployCommand())
    commands = export_manifest(app)["command"]["subcommands"]
    for alias in ("dep", "d"):
        assert commands[alias] == {**commands["deploy"], "name": alias, "hidden": True}


def test_style_tags_are_removed(app: Application):
    app.add(DeployCommand())
    info = get_cmd_info(app, "deploy")
    assert info
    assert info.description == "Deploys to prod, not to <stage>."
    params = {p.name: p for p in info.params}
    assert params["target"].help == "Where to"
    assert params["force"].help == "Use force"
    assert params["broken"].help == "<fg=rainbow>All</>"  # cleo can't format it either
