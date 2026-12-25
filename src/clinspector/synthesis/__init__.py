"""Generate CLI applications from `CommandInfo` objects."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any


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


def python_name(param: Param) -> str:
    """The name of `param` as an identifier (cyclopts has names like `source.host`)."""
    return param.name.replace(".", "__")


def by_param_name(cmd_info: CommandInfo, values: dict[str, Any]) -> dict[str, Any]:
    """Return `values`, given by `python_name()`, by the names of the params."""
    names = {python_name(p): p.name for p in cmd_info.params}
    return {names.get(name, name): value for name, value in values.items()}
