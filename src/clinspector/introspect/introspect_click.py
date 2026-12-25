import dataclasses
import enum
from typing import TYPE_CHECKING, Any

from clinspector.introspect._utils import (
    auto_envvar,
    click_range,
    first_envvar,
    is_help_option,
    resolve_command,
    subcommands,
    type_name,
    usage_width,
    visible_help,
)
from clinspector.models import commandinfo, param


if TYPE_CHECKING:
    import click


_PARAM_FIELDS = {f.name for f in dataclasses.fields(param.Param)}


def _parse_param(p: click.Parameter, ctx: click.Context) -> param.Param:
    """Convert a click `Parameter` into a `Param`."""
    dct: dict[str, Any] = {k: v for k, v in p.to_info_dict().items() if k in _PARAM_FIELDS}
    choices = getattr(p.type, "choices", None)
    dct["envvar"] = first_envvar(p.envvar) or auto_envvar(p, ctx)
    # click accepts (and lists in `--help`) the names of enum members
    dct["choices"] = (
        [c.name if isinstance(c, enum.Enum) else str(c) for c in choices]
        if choices is not None
        else None
    )
    dct["metavar"] = p.metavar
    dct["is_eager"] = p.is_eager
    dct["expose_value"] = p.expose_value
    dct["type"] = type_name(p.type)
    dct["case_sensitive"] = bool(getattr(p.type, "case_sensitive", True))
    dct |= click_range(p.type)
    dct.setdefault("hidden", getattr(p, "hidden", False))
    dct["deprecated"] = bool(getattr(p, "deprecated", False))  # bool or message
    dct["is_help"] = is_help_option(p)
    if not dct.get("is_flag"):
        dct["flag_value"] = False  # click reports None for options that are no flags
        dct["value_optional"] = bool(getattr(p, "_flag_needs_value", False))
    return param.Param(**dct)


def parse(
    command: click.Command,
    parent: click.Context | None = None,
    name: str | None = None,
) -> commandinfo.CommandInfo:
    """Get a `CommandInfo` dataclass for given click `Command`.

    Args:
        command: The **click** `Command` to get info for.
        parent: The optional parent context
        name: The name the command is registered with (defaults to its own name)
    """
    name = name or command.name or ""
    # like `make_context()`: the settings contain the names of the help option, which click
    # creates below and keeps for the command
    ctx = command.context_class(command, parent=parent, info_name=name, **command.context_settings)
    # a fixed width instead of the terminal's (ctx.make_formatter), for reproducible docs
    formatter = ctx.formatter_class(
        width=usage_width(ctx.terminal_width, ctx.max_content_width),
        max_width=ctx.max_content_width,
    )
    pieces = command.collect_usage_pieces(ctx)
    formatter.write_usage(ctx.command_path, " ".join(pieces), prefix="")
    return commandinfo.CommandInfo(
        name=name,
        description=visible_help(command.help or command.short_help or ""),
        # a nameless root (typer apps by default) adds no leading space
        usage=formatter.getvalue().strip(),
        params=[_parse_param(p, ctx) for p in command.get_params(ctx)],
        subcommands={
            n: parse(sub, parent=ctx, name=n) if sub else commandinfo.CommandInfo(name=n)
            for n, sub in subcommands(command, ctx).items()
        },
        deprecated=bool(command.deprecated),
        epilog=command.epilog,
        hidden=command.hidden,
        callback=command.callback,
    )


def get_info(
    instance: click.Command,
    command: str | None = None,
) -> commandinfo.CommandInfo:
    """Return a `CommandInfo` object for command of given click Command / Group.

    Args:
        instance: A **click** `Command` or `Group` instance
        command: The command to get info for (supports dot notation for subcommands).
    """
    return resolve_command(parse(instance), command)
