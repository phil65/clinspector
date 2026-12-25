"""Module for generating ArgumentParser CLI implementations from CommandInfo objects."""

import argparse
from typing import TYPE_CHECKING, Any

from clinspector.models.commandinfo import is_positional
from clinspector.synthesis import is_help_param, stored_value


if TYPE_CHECKING:
    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param


def _help(text: str | None) -> str | None:
    """Escape `%` for argparse, which treats help strings as format strings."""
    return text.replace("%", "%%") if text else text


def _flag_action(param: Param) -> dict[str, Any]:
    """Return the argparse action and the default for a flag."""
    value, default = stored_value(param), param.default
    if param.opts and param.secondary_opts:
        return {"action": argparse.BooleanOptionalAction, "default": default or False}
    if value is True:
        return {"action": "store_true", "default": default or False}
    if value is False:
        return {"action": "store_false", "default": default}
    if param.multiple:
        default = list(default) if isinstance(default, tuple) else default  # it's appended to
        return {"action": "append_const", "const": value, "default": default}
    return {"action": "store_const", "const": value, "default": default}


def _add_param(parser: argparse.ArgumentParser, param: Param) -> None:
    """Add a parameter to an ArgumentParser instance.

    Args:
        parser: The parser to add the parameter to
        param: The parameter to add
    """
    if is_help_param(param):
        return
    kwargs: dict[str, Any] = {
        "help": argparse.SUPPRESS if param.hidden else _help(param.help),
        "default": param.default,
    }
    if param.choices:
        kwargs["choices"] = param.choices
    if param.metavar:
        kwargs["metavar"] = param.metavar
    if param.deprecated:
        kwargs["deprecated"] = True

    if not is_positional(param):  # It's an optional argument
        kwargs["dest"] = param.name
        if param.count:
            kwargs["action"] = "count"
            kwargs.pop("metavar", None)
        elif param.is_flag:
            kwargs |= _flag_action(param)
            kwargs.pop("metavar", None)
            kwargs.pop("choices", None)
        else:
            if param.multiple:
                kwargs["action"] = "append"
            if isinstance(param.nargs, int) and param.nargs > 1:
                kwargs["nargs"] = param.nargs
        if param.required:
            kwargs["required"] = True
        parser.add_argument(*(param.opts or param.secondary_opts), **kwargs)
    else:  # It's a positional argument
        if param.multiple or param.nargs == -1:
            kwargs["nargs"] = "+" if param.required else "*"
        elif not param.required:
            kwargs["nargs"] = "?"
        elif isinstance(param.nargs, int | str) and param.nargs not in (1, None):
            kwargs["nargs"] = param.nargs
        parser.add_argument(param.name, **kwargs)


def _populate(parser: argparse.ArgumentParser, cmd_info: CommandInfo, depth: int = 0) -> None:
    for param in cmd_info.params:
        _add_param(parser, param)
    if not cmd_info.subcommands:
        return
    dest = "command" if depth == 0 else f"{cmd_info.name}_command"
    subparsers = parser.add_subparsers(title="commands", dest=dest, required=True)
    for name, subcmd in cmd_info.subcommands.items():
        # argparse lists the commands that have a `help`, SUPPRESS would be printed
        listed: dict[str, Any] = {} if subcmd.hidden else {"help": _help(subcmd.description)}
        subparser = subparsers.add_parser(
            name,
            **listed,
            description=subcmd.description,
            epilog=subcmd.epilog,
        )
        _populate(subparser, subcmd, depth + 1)


def create_parser(cmd_info: CommandInfo) -> argparse.ArgumentParser:
    """Create an ArgumentParser from a CommandInfo object.

    Args:
        cmd_info: The CommandInfo object to convert

    Returns:
        An ArgumentParser with all commands and (nested) subcommands
    """
    parser = argparse.ArgumentParser(
        prog=cmd_info.name,
        description=cmd_info.description,
        epilog=cmd_info.epilog,
    )
    _populate(parser, cmd_info)
    return parser
