import enum
from typing import TYPE_CHECKING, Any

from typer import _click
from typer.core import TyperArgument, TyperOption
from typer.main import get_command

from clinspector.introspect._utils import (
    annotation_type_name,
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
    import typer


def _choice_str(choice: Any) -> str:
    """Return a choice as typer accepts it (and lists it in `--help`): enum members by value."""
    return str(choice.value) if isinstance(choice, enum.Enum) else str(choice)


def _typer_range(p: _click.Parameter, info: Any) -> dict[str, Any]:
    """Return the range fields of a typer parameter with `min` / `max` (typer >= 0.26)."""
    lo, hi = getattr(p, "min", None), getattr(p, "max", None)
    # typer checks `min <= value <= max` (count options get `min=0` without a check)
    if getattr(p, "count", False) and getattr(info, "min", None) is None:
        lo = None
    if lo is None and hi is None:
        return {}
    return {"min_value": lo, "max_value": hi, "clamp": bool(getattr(info, "clamp", False))}


def _parse_param(p: _click.Parameter, ctx: _click.Context) -> param.Param:
    annotation = choices = None
    click_type = getattr(p, "type", None)
    constraints: dict[str, Any] = {}
    if isinstance(p, TyperOption | TyperArgument) and (
        descriptor := getattr(p, "type_descriptor", None)
    ):
        # typer versions with a type descriptor (original Python annotation)
        annotation = descriptor.annotation
        choices = descriptor.choices
        constraints = _typer_range(p, descriptor.parameter_info)
        constraints["case_sensitive"] = bool(descriptor.case_sensitive)
    else:
        # other typer versions only expose the click ParamType
        choices = getattr(click_type, "choices", None)
        constraints = click_range(click_type)
        constraints["case_sensitive"] = bool(getattr(click_type, "case_sensitive", True))
    opt = p if isinstance(p, TyperOption) else None
    return param.Param(
        name=p.name,
        param_type_name="argument" if p.param_type_name == "argument" else "option",
        opts=p.opts,
        secondary_opts=p.secondary_opts,
        type=annotation_type_name(annotation) or type_name(click_type),
        required=p.required,
        nargs=p.nargs,
        multiple=p.multiple,
        default=p.default,
        envvar=first_envvar(p.envvar) or auto_envvar(p, ctx),
        help=getattr(p, "help", None),
        hidden=getattr(p, "hidden", False),
        is_eager=p.is_eager,
        expose_value=p.expose_value,
        metavar=p.metavar,
        choices=[_choice_str(c) for c in choices] if choices is not None else None,
        prompt=opt.prompt if opt else None,
        is_flag=opt.is_flag if opt else False,
        flag_value=bool(getattr(opt, "flag_value", opt.is_flag)) if opt else False,
        count=opt.count if opt else False,
        # bool or message; typer's bundled click has no parameter deprecation (yet)
        deprecated=bool(getattr(p, "deprecated", False)),
        is_help=is_help_option(p),
        **constraints,
    )


def parse(
    command: _click.Command,
    parent: _click.Context | None = None,
    name: str | None = None,
) -> commandinfo.CommandInfo:
    """Get a `CommandInfo` dataclass for given Typer (vendored click) `Command`.

    Args:
        command: The `Command` to get info for.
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
    instance: typer.Typer | _click.Command, command: str | None = None
) -> commandinfo.CommandInfo:
    """Return a `CommandInfo` object for command of given Typer object.

    Args:
        instance: A `Typer` instance, or a command of typer's bundled click
                  (as `typer.main.get_command` returns it)
        command: The command to get info for (supports dot notation for subcommands).
    """
    root = instance if isinstance(instance, _click.Command) else get_command(instance)
    return resolve_command(parse(root), command)
