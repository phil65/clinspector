"""Generate CLI applications from `CommandInfo` objects."""

from collections.abc import Callable, Iterable
import keyword
from typing import TYPE_CHECKING, Any

from clinspector.models.commandinfo import is_positional


if TYPE_CHECKING:
    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param


type Handler = Callable[[CommandInfo, dict[str, Any]], Any]
"""Called with the invoked command and its parsed parameter values."""


_HELP_OPTS = {"-h", "--help"}


def is_help_param(param: Param) -> bool:
    """Whether the param is an (auto-generated) help option.

    Frameworks add their own help option, so these are skipped when synthesizing.
    """
    return param.is_help or (param.is_flag and bool(param.opts) and set(param.opts) <= _HELP_OPTS)


def stored_value(param: Param) -> Any:
    """Return the value the flag `param` stores when given (`True` if it isn't known)."""
    if not param.opts:  # only `--no-cache`
        return False
    return True if param.secondary_opts or param.flag_value is None else param.flag_value


def is_constant(param: Param) -> bool:
    """Whether `param` is a flag that stores another value than a bool."""
    return (
        param.is_flag
        and not (param.count or param.multiple)
        and not isinstance(stored_value(param), bool)
    )


def option_decls(param: Param) -> list[str]:
    """Return the names of an option as declared in click and typer (`--x/--no-x`)."""
    if not param.opts:
        return [f" /{o}" for o in param.secondary_opts]
    if param.is_flag and param.secondary_opts:  # not `--empty-tags` of cyclopts
        return [f"{param.opts[0]}/{param.secondary_opts[0]}", *param.opts[1:]]
    return list(param.opts)


def _identifier(name: str) -> str:
    """Return `name` with the characters of a Python identifier."""
    name = "".join(c if f"_{c}".isidentifier() else "_" for c in name.replace(".", "__"))
    return name if name.isidentifier() else f"_{name}"  # empty, or starts with a digit


def python_name(param: Param) -> str:
    """The name of `param` for click (cyclopts has names like `source.host`, cleo `dry-run`).

    Click itself makes an identifier of an argument's name.
    """
    return param.name.replace(".", "__") if is_positional(param) else _identifier(param.name)


def identifiers(names: Iterable[str], reserved: Iterable[str] = ()) -> list[str]:
    """Return the param names as different Python identifiers (`dry-run` as `dry_run`)."""
    result: list[str] = []
    used = set(reserved)
    for name in names:
        base = _identifier(name)
        identifier = base = f"{base}_" if keyword.iskeyword(base) else base
        number = 2
        while identifier in used:
            identifier = f"{base}_{number}"
            number += 1
        used.add(identifier)
        result.append(identifier)
    return result


def merge_values(values: Iterable[tuple[Param, Any]]) -> dict[str, Any]:
    """Return the values of an app's params by the names of the params.

    Of several options with one name (`--upper` / `--lower`), the last one with another value
    than its default counts. A plain flag without a default is `False` if it isn't given.
    """
    result: dict[str, Any] = {}
    for param, value in values:
        if result.get(param.name) is None or value not in (None, [], param.default):
            result[param.name] = value
        if result[param.name] is None and param.is_flag and stored_value(param) is True:
            result[param.name] = False
    return result


def by_param_name(cmd_info: CommandInfo, values: dict[str, Any]) -> dict[str, Any]:
    """Return `values`, given by `python_name()`, by the names of the params."""
    names = {python_name(p): p.name for p in cmd_info.params}
    return {names.get(name, name): value for name, value in values.items()}
