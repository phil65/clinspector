"""Module for generating Click CLI implementations from CommandInfo objects."""

import re
from typing import TYPE_CHECKING, Any

from clinspector.models.commandinfo import is_positional
from clinspector.synthesis import (
    by_param_name,
    is_help_param,
    option_decls,
    python_name,
    stored_value,
)


if TYPE_CHECKING:
    from clinspector.synthesis import Handler


if TYPE_CHECKING:
    from collections.abc import Callable

    import click

    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param


# The label click appends to the help of a deprecated parameter.
_DEPRECATED_LABEL = re.compile(r"\s*\(DEPRECATED(?::\s*(?P<msg>.*))?\)\Z", re.DOTALL)


def _deprecation(param_info: Param) -> tuple[str | None, bool | str]:
    """Return the help text and click's `deprecated` value for a parameter.

    Introspected click parameters carry click's deprecation label in their help;
    it is moved back into `deprecated` (with its message) so it is not shown twice.
    Click rejects deprecated parameters that are required: those stay undeprecated.
    """
    help_text = param_info.help
    if not param_info.deprecated or param_info.required:
        return help_text, False
    if help_text and (match := _DEPRECATED_LABEL.search(help_text)):
        return help_text[: match.start()] or None, match["msg"] or True
    return help_text, True


def _create_param(param_info: Param) -> click.Parameter:
    """Convert a Param object to a Click Parameter."""
    import click

    kwargs: dict[str, Any] = {}
    if param_info.choices:
        kwargs["type"] = click.Choice(param_info.choices, case_sensitive=param_info.case_sensitive)
    if param_info.metavar:
        kwargs["metavar"] = param_info.metavar
    help_text, deprecated = _deprecation(param_info)
    if deprecated:
        kwargs["deprecated"] = deprecated

    if not is_positional(param_info):  # It's an option
        kwargs.update(
            help=help_text,
            required=param_info.required,
            hidden=param_info.hidden,
            multiple=param_info.multiple,
            envvar=param_info.envvar,
        )
        if isinstance(param_info.nargs, int) and param_info.nargs > 1:
            kwargs["nargs"] = param_info.nargs
        if param_info.default is not None:
            kwargs["default"] = param_info.default
        if param_info.count:
            kwargs["count"] = True
        elif param_info.is_flag and not param_info.secondary_opts:
            kwargs["is_flag"] = True
            if (value := stored_value(param_info)) is not True:
                kwargs["flag_value"] = value
                if not isinstance(value, str | int | float):  # click converts items of a list
                    kwargs.setdefault("type", click.UNPROCESSED)
        return click.Option([python_name(param_info), *option_decls(param_info)], **kwargs)

    # It's an argument
    kwargs["required"] = param_info.required
    if param_info.multiple or param_info.nargs == -1:
        kwargs["nargs"] = -1
    elif isinstance(param_info.nargs, int) and param_info.nargs > 1:
        kwargs["nargs"] = param_info.nargs
    if param_info.default is not None and not param_info.required:
        kwargs["default"] = param_info.default
    return click.Argument([python_name(param_info)], **kwargs)


def _create_params(cmd_info: CommandInfo) -> list[click.Parameter]:
    return [_create_param(p) for p in cmd_info.params if not is_help_param(p)]


def _callback(cmd_info: CommandInfo, handler: Handler | None) -> Callable[..., Any] | None:
    if handler is None:
        return None

    def callback(**kwargs: Any) -> Any:
        return handler(cmd_info, by_param_name(cmd_info, kwargs))

    return callback


def _create_command(cmd_info: CommandInfo, handler: Handler | None = None) -> click.Command:
    """Create a Click Command from a CommandInfo object."""
    import click

    return click.Command(
        name=cmd_info.name,
        help=cmd_info.description,
        params=_create_params(cmd_info),
        callback=_callback(cmd_info, handler),
        hidden=cmd_info.hidden,
        epilog=cmd_info.epilog,
        deprecated=cmd_info.deprecated,
    )


def create_group(cmd_info: CommandInfo, handler: Handler | None = None) -> click.Group:
    """Create a Click Group from a CommandInfo object.

    Args:
        cmd_info: The CommandInfo object to convert
        handler: Called with the invoked (sub)command's info and its parsed values.
                 Groups are invoked before their subcommands, as usual for click.

    Returns:
        A Click Group object with all commands and subcommands
    """
    import click

    group = click.Group(
        name=cmd_info.name,
        help=cmd_info.description,
        params=_create_params(cmd_info),
        callback=_callback(cmd_info, handler),
        hidden=cmd_info.hidden,
        epilog=cmd_info.epilog,
        deprecated=cmd_info.deprecated,
    )

    # Add all subcommands recursively
    for name, subcmd in cmd_info.subcommands.items():
        cmd = (
            create_group(subcmd, handler)
            if subcmd.subcommands
            else _create_command(subcmd, handler)
        )
        group.add_command(cmd, name=name)
    return group
