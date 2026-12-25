"""Helpers shared by the framework introspection modules."""

from collections.abc import Sequence
import contextlib
import re
import types
import typing
from typing import TYPE_CHECKING, Any

from clinspector.log import get_logger


if TYPE_CHECKING:
    from clinspector.models.commandinfo import CommandInfo


logger = get_logger(__name__)


def usage_width(terminal_width: int | None = None, max_content_width: int | None = None) -> int:
    """Return the width usage strings are wrapped at, independent of the terminal.

    Follows click's rule for a terminal wider than `max_content_width` (80 by default,
    giving 78 columns), so generated docs are the same on every machine. Widths an app
    sets itself (click's `terminal_width` / `max_content_width` context settings) are kept.

    Args:
        terminal_width: An explicitly configured width.
        max_content_width: An explicitly configured maximum width.
    """
    return terminal_width or max((max_content_width or 80) - 2, 50)


def resolve_command(info: CommandInfo, command: str | None) -> CommandInfo:
    """Return the subcommand of `info` addressed by `command`.

    `command` may be a subcommand name or alias, a dotted path (`"group.sub"`) or a path that
    starts with the name of the root command (`"tool.group.sub"`). An exact key match
    (frameworks like cleo use names containing spaces) wins over path splitting.

    If no matching subcommand exists, the root `info` is returned.

    Args:
        info: The root command.
        command: The (dotted) name of the subcommand to look up.
    """
    if not command:
        return info
    with contextlib.suppress(KeyError):
        return info[command]
    parts = command.split(".")
    if parts[0] == info.name and parts[0] not in info.subcommands:
        parts = parts[1:]
    current = info
    try:
        for part in parts:
            current = current[part]
    except KeyError:
        return info
    return current


def first_envvar(envvar: Any) -> str | None:
    """Normalize an envvar setting (string, sequence or None) to a single name."""
    if isinstance(envvar, str):
        return envvar or None
    if isinstance(envvar, Sequence) and envvar and isinstance(envvar[0], str):
        return envvar[0]
    return None


def auto_envvar(param: Any, ctx: Any) -> str | None:
    """Return the variable click reads for `param` with an `auto_envvar_prefix`.

    Options without a value for the callback (`--help`, `--version`) are left out.
    """
    if not (ctx.auto_envvar_prefix and getattr(param, "allow_from_autoenv", False)):
        return None
    return f"{ctx.auto_envvar_prefix}_{param.name.upper()}" if param.expose_value else None


def is_help_option(param: Any) -> bool:
    """Whether `param` is click's own help option, or one made with `click.help_option()`."""
    callback = getattr(param, "callback", None)
    return getattr(callback, "__qualname__", None) == "help_option.<locals>.show_help"


def visible_help(text: str) -> str:
    r"""Return the part of a click help text that `--help` shows.

    Click cuts the text at a form feed. Lines with only a `\b` mark paragraphs that keep
    their line breaks.
    """
    lines = text.partition("\f")[0].rstrip().split("\n")
    return "\n".join(line for line in lines if line.strip(" ") != "\b")


def subcommands(command: Any, ctx: Any) -> dict[str, Any]:
    """Return the subcommands of a click command, `None` for those that can't be loaded.

    Registered commands come first, in their order (`list_commands()` sorts them), followed
    by those only `list_commands()` knows (lazy groups, `CommandCollection`).
    """
    result = dict(getattr(command, "commands", {}))
    if not hasattr(command, "list_commands"):
        return result
    try:
        listed = list(command.list_commands(ctx))
    except Exception, SystemExit:
        logger.warning("Could not list the subcommands of %r", command.name, exc_info=True)
        return result
    for name in listed:
        try:
            sub = command.get_command(ctx, name)
        except Exception, SystemExit:  # e.g. `sys.exit("needs the extra 'x'")`
            logger.warning("Could not load subcommand %r", name, exc_info=True)
            result[name] = None
        else:
            if sub is not None:
                result[name] = sub
    # some groups register a command as `build | b` and list it as `build`
    shown = {id(result.get(name)) for name in listed}
    return {
        name: sub
        for name, sub in result.items()
        if name in listed or id(sub) not in shown or not re.search(r"[\s|,]", name)
    }


_CLICK_TYPE_NAMES = {
    "text": "str",
    "integer": "int",
    "integer range": "int",
    "float range": "float",
    "boolean": "bool",
    "filename": "file",
}


def type_name(obj: Any) -> str | None:
    """Return a normalized type name for a Python type or a click `ParamType`.

    Python types map to their name (`int` -> `"int"`), click types to the matching
    Python-style name (`click.INT` -> `"int"`, `click.Path()` -> `"path"`).
    """
    if obj is None:
        return None
    if isinstance(obj, type):
        return obj.__name__
    if isinstance(name := getattr(obj, "name", None), str):  # click ParamType
        return _CLICK_TYPE_NAMES.get(name, name)
    name = getattr(obj, "__name__", None)  # callables like argparse `type=` functions
    return None if name in (None, "<lambda>") else name


def annotation_type_name(annotation: Any) -> str | None:
    """Return a type name for a Python type annotation.

    `Annotated`, optional (`X | None`) and container (`list[X]`, `tuple[X, ...]`)
    annotations are unwrapped to the item type, `Literal` maps to `"choice"`.
    """
    origin = typing.get_origin(annotation)
    args = [a for a in typing.get_args(annotation) if a is not type(None) and a is not Ellipsis]
    if origin is typing.Annotated:
        return annotation_type_name(args[0])
    if origin is typing.Literal:
        return "choice"
    if origin in (typing.Union, types.UnionType) and len(args) == 1:
        return annotation_type_name(args[0])
    if origin in (list, tuple, set, frozenset, Sequence) and args:
        return annotation_type_name(args[0])
    if isinstance(annotation, type):
        return annotation.__name__
    return None


def click_range(click_type: Any) -> dict[str, Any]:
    """Return the `Param` range fields of a click `IntRange` / `FloatRange` (else `{}`)."""
    if not all(hasattr(click_type, a) for a in ("min", "max", "min_open", "max_open", "clamp")):
        return {}
    return {
        "min_value": click_type.min,
        "max_value": click_type.max,
        "min_open": bool(click_type.min_open),
        "max_open": bool(click_type.max_open),
        "clamp": bool(click_type.clamp),
    }
