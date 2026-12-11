import enum
from typing import TYPE_CHECKING, Any

from typer import _click
from typer.core import TyperArgument, TyperOption
from typer.main import get_command

from clinspector.introspect._utils import (
    annotation_type_name,
    click_range,
    first_envvar,
    resolve_command,
    type_name,
    usage_width,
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


def _parse_param(p: _click.Parameter) -> param.Param:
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
        envvar=first_envvar(p.envvar),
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
        **constraints,
    )


def parse(
    command: _click.Command,
    parent: _click.Context | None = None,
) -> commandinfo.CommandInfo:
    """Get a `CommandInfo` dataclass for given Typer (vendored click) `Command`.

    Args:
        command: The `Command` to get info for.
        parent: The optional parent context
    """
    ctx = command.context_class(command, parent=parent)
    subcommands = getattr(command, "commands", {})
    # a fixed width instead of the terminal's (ctx.make_formatter), for reproducible docs
    formatter = ctx.formatter_class(
        width=usage_width(ctx.terminal_width, ctx.max_content_width),
        max_width=ctx.max_content_width,
    )
    pieces = command.collect_usage_pieces(ctx)
    formatter.write_usage(ctx.command_path, " ".join(pieces), prefix="")
    usage = formatter.getvalue().rstrip("\n")
    # Generate the full usage string based on parents if any, i.e. `root sub1 sub2 ...`.
    full_path = []
    current: _click.Context | None = ctx
    while current is not None:
        name = current.command.name.lower() if current.command.name else ""
        full_path.append(name)
        current = current.parent
    full_path.reverse()
    return commandinfo.CommandInfo(
        name=command.name or "",
        description=command.help or command.short_help or "",
        # a nameless root (typer apps by default) adds no leading space
        usage=(" ".join(p for p in full_path if p) + usage).strip(),
        params=[_parse_param(p) for p in command.get_params(ctx)],
        subcommands={k: parse(v, parent=ctx) for k, v in subcommands.items()},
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
