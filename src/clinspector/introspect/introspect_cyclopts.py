"""Introspection module for cyclopts CLI applications."""

import enum
import inspect
import types
import typing
from typing import TYPE_CHECKING, Any

from cyclopts.help import InlineText, format_doc

from clinspector.introspect._utils import annotation_type_name, first_envvar, resolve_command
from clinspector.log import get_logger
from clinspector.models import commandinfo, param


if TYPE_CHECKING:
    from cyclopts import App
    from cyclopts.argument import Argument


logger = get_logger(__name__)


def _parse_argument(argument: Argument, name: str) -> param.Param:
    """Convert a cyclopts `Argument` into a `Param` called `name`."""
    field_info = argument.field_info
    positional = argument.is_positional_only() or argument.is_var_positional()
    names = list(argument.names)
    negatives = list(argument.negatives)
    opts = [] if positional else [n for n in names if n not in negatives]
    default = field_info.default
    choices = argument.get_choices()
    hint = argument.hint
    # the number of words for one value, and whether there can be several values
    words, multiple = argument.token_count()
    open_ended = positional or bool(argument.parameter.consume_multiple)  # `--tags a b c`
    # `is_flag()` is False for `bool | None`, but such an option takes no value either
    is_flag = argument.is_flag() or (not positional and _strip_optional(hint) is bool)
    return param.Param(
        name=name,
        help=argument.parameter.help or None,
        default=None if default is inspect.Parameter.empty else default,
        required=bool(argument.required),
        opts=opts,
        secondary_opts=negatives if not positional else [],
        is_flag=is_flag,
        flag_value=is_flag and not argument.parameter.count,
        param_type_name="argument" if positional else "option",
        multiple=multiple,
        count=bool(argument.parameter.count),
        allow_positional=not positional and argument.index is not None,
        nargs=-1 if multiple and open_ended else max(words, 1),
        hidden=not argument.show,
        metavar=names[0] if positional and names else None,
        envvar=first_envvar(argument.parameter.env_var),
        choices=[str(c) for c in choices] if choices else None,
        case_sensitive=_enum_case_sensitive(hint, argument.parameter.name_transform),
        type=annotation_type_name(hint),
        **_number_range(argument.parameter.validator),
    )


def _number_range(validators: Any) -> dict[str, Any]:
    """Return the range fields of a `cyclopts.validators.Number` among `validators`."""
    from cyclopts.validators import Number

    if not isinstance(validators, tuple | list):
        validators = (validators,)
    number = next((v for v in validators if isinstance(v, Number)), None)
    if number is None:
        return {}
    fields: dict[str, Any] = {}
    if number.gte is not None or number.gt is not None:
        open_ = number.gte is None
        fields |= {"min_value": number.gt if open_ else number.gte, "min_open": open_}
    if number.lte is not None or number.lt is not None:
        open_ = number.lte is None
        fields |= {"max_value": number.lt if open_ else number.lte, "max_open": open_}
    return fields


def _enum_case_sensitive(hint: Any, name_transform: Any) -> bool:
    """Whether cyclopts matches the members of an `Enum` hint case-sensitively.

    cyclopts runs the `name_transform` (default: lowercase, `_` -> `-`) over both the
    member names and the given value, so the default matches `RED` and `red` alike.
    """
    hint = _strip_optional(hint)
    if typing.get_origin(hint) in (list, set, tuple, frozenset) and typing.get_args(hint):
        hint = typing.get_args(hint)[0]
    if not (isinstance(hint, type) and issubclass(hint, enum.Enum)):
        return True
    if name_transform is None:
        from cyclopts import default_name_transform as name_transform
    try:
        return any(name_transform(m.upper()) != name_transform(m.lower()) for m in hint.__members__)
    except Exception:  # noqa: BLE001
        return True


def _strip_optional(hint: Any) -> Any:
    args = [a for a in typing.get_args(hint) if a is not type(None)]
    if typing.get_origin(hint) in (typing.Union, types.UnionType) and len(args) == 1:
        return args[0]
    return hint


def _extract_params_from_app(app: App) -> list[param.Param]:
    """Extract parameters from a cyclopts App's default command."""
    if not app.default_command:
        return []
    collection = app.assemble_argument_collection(parse_docstring=True)
    params = []
    parameter = ""  # of the function, followed by the fields of its dataclass or model
    for argument in collection:
        if not argument.keys:
            parameter = argument.field_info.name
        if not argument.children:
            params.append(_parse_argument(argument, ".".join((parameter, *argument.keys))))
    return params


def _usage(name: str, params: list[param.Param], has_subcommands: bool) -> str:
    """Return a usage line like cyclopts builds it for `--help`."""
    shown = [p for p in params if not p.hidden]
    options = [p for p in shown if p.is_option and not p.allow_positional]
    arguments = [p for p in shown if not p.is_option or p.allow_positional]
    parts = [name]
    if has_subcommands:
        parts.append("COMMAND")
    for p in options:
        if p.required:
            parts += [p.opts[0], "CHOICE" if p.choices else (p.type or "").upper()]
    if any(not p.required for p in options):
        parts.append("[OPTIONS]")
    for p in arguments:
        if p.required:
            label = p.metavar or p.opts[0].lstrip("-").upper()
            parts.append(f"{label}..." if p.nargs == -1 else label)
    if optional := [p for p in arguments if not p.required]:
        parts.append("[ARGS...]" if any(p.nargs == -1 for p in optional) else "[ARGS]")
    return " ".join(p for p in parts if p)


def _description(app: App) -> str:
    """Return the description `--help` shows: the docstring without its parameter section."""
    doc = format_doc(app, "plaintext")
    return str(doc.primary_renderable) if isinstance(doc, InlineText) else ""


def _parse_app(
    app: App, parent_name: str = "", registered_name: str | None = None
) -> commandinfo.CommandInfo:
    """Parse a cyclopts App into a CommandInfo object.

    Args:
        app: Cyclopts App instance
        parent_name: Name of parent command for building full paths
        registered_name: Name the command is registered with (the app can have another one)

    Returns:
        CommandInfo object
    """
    # Get app name - cyclopts apps can have multiple names via tuples
    name = registered_name or (app.name[0] if app.name else "")
    # Build full name including parent
    full_name = f"{parent_name} {name}".strip() if parent_name else name

    # Extract parameters from default command
    params = _extract_params_from_app(app)

    # Parse subcommands
    subcommands = {}
    seen: dict[int, str] = {}
    # Commands of apps registered with `name="*"` belong to the app itself
    apps = (app, *app._flattened_subapps)
    flags = {flag for a in apps for flag in (*a.help_flags, *a.version_flags)}
    for cmd_name in app:
        # Skip help and version commands
        if cmd_name in flags:
            continue
        # aliases (`name=["build", "b"]`) share one App (or CommandSpec, if loaded lazily)
        registered = app._get_item(cmd_name)
        if first := seen.get(id(registered)):
            subcommands[first].aliases.append(cmd_name)
            continue
        seen[id(registered)] = cmd_name
        try:
            subcommands[cmd_name] = _parse_app(app[cmd_name], full_name, cmd_name)
        except Exception:
            # Create minimal command info for problematic subcommands
            logger.warning("Could not inspect command %r", cmd_name, exc_info=True)
            subcommands[cmd_name] = commandinfo.CommandInfo(name=cmd_name)

    return commandinfo.CommandInfo(
        name=name,
        description=_description(app),
        usage=app.usage
        or _usage(full_name, params, any(not c.hidden for c in subcommands.values())),
        params=params,
        subcommands=subcommands,
        hidden=not app.show,
        epilog=getattr(app, "epilog", None),
        callback=app.default_command,
    )


def get_info(instance: App, command: str | None = None) -> commandinfo.CommandInfo:
    """Return a CommandInfo object for command of given cyclopts App.

    Args:
        instance: A cyclopts App instance
        command: The command to get info for (supports dot notation for subcommands)

    Returns:
        CommandInfo object with extracted information
    """
    return resolve_command(_parse_app(instance), command)
