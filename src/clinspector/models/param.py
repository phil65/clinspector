import dataclasses
import datetime as dt
import decimal
import enum
import math
import os
from typing import Any, Literal
import uuid


ParamTypeName = Literal["option", "argument"]


# values that are given as text on a command line
_TEXT_TYPES = (os.PathLike, dt.date, dt.time, dt.timedelta, decimal.Decimal, uuid.UUID)


def _json_value(value: Any) -> Any:
    """Return the JSON form of `value`, `None` if there is none (a stream, a function)."""
    if isinstance(value, enum.Enum):
        return _json_value(value.value)
    if isinstance(value, set | frozenset):
        value = sorted(value, key=str)
    if isinstance(value, list | tuple):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)  # `Infinity` and `NaN` are no JSON
    if isinstance(value, _TEXT_TYPES):
        return str(value)
    return value if isinstance(value, bool | int | float | str) else None


@dataclasses.dataclass
class Param:
    """Framework-independent description of a CLI parameter (option or argument)."""

    count: bool = False
    """Whether the parameter increments an integer."""
    default: Any = None
    """The default value of the parameter."""
    envvar: str | None = None
    """The environment variable name for this parameter."""
    flag_value: Any = None
    """Value the flag stores when given (`True` for plain flags; any value for click's
    `flag_value=...` or argparse's `store_const`), `None` if unknown (e.g. a parsed help text)."""
    help: str | None = None
    """A formatted help text for this parameter."""
    hidden: bool = False
    """Whether this parameter is hidden."""
    is_flag: bool = False
    """Whether the parameter is a flag."""
    multiple: bool = False
    """Whether the parameter is accepted multiple times and recorded."""
    name: str = ""
    """The name of this parameter."""
    nargs: int | str | None = 1
    """The number of arguments this parameter matches. (Argparse may return * / ?)"""
    opts: list[str] = dataclasses.field(default_factory=list)
    """Options for this parameter."""
    param_type_name: ParamTypeName = "option"
    """Whether this parameter is an option or a positional argument."""
    prompt: Any = None
    """Whether user is prompted for this parameter."""
    required: bool = False
    """Whether the parameter is required."""
    secondary_opts: list[str] = dataclasses.field(default_factory=list)
    """Secondary options for this parameter (e.g. `--no-flag`)."""
    type: str | None = None
    """Name of the value type (`"str"`, `"int"`, `"float"`, `"bool"`, `"path"`, ...)."""
    expose_value: bool = True
    """Whether value is passed onwards to the command callback and stored in context."""
    is_eager: bool = False
    """Whether the param is eager."""
    metavar: str | None = None
    """How value is represented in the help page."""
    choices: list[str] | None = None
    """List of valid choices for this parameter."""
    case_sensitive: bool = True
    """Whether `choices` are matched case-sensitively."""
    min_value: float | None = None
    """Lower bound of a numeric value (an int for integer ranges), `None` if unbounded."""
    max_value: float | None = None
    """Upper bound of a numeric value (an int for integer ranges), `None` if unbounded."""
    min_open: bool = False
    """Whether `min_value` itself is excluded (`value > min_value`)."""
    max_open: bool = False
    """Whether `max_value` itself is excluded (`value < max_value`)."""
    clamp: bool = False
    """Whether out-of-range values are clamped to the bounds instead of rejected."""
    is_help: bool = False
    """Whether this is click's or typer's help option, which can have other names than `--help`."""
    deprecated: bool = False
    """Whether this parameter is deprecated."""
    allow_positional: bool = False
    """Whether an option may be given by position as well (cyclopts: `add 1` or `add --a 1`)."""
    value_optional: bool = False
    """Whether a click option may be given without its value (`flag_value` on an option that
    is no flag, `prompt_required=False`). Argparse and cappa have `nargs="?"` for this."""

    @property
    def opt_str(self) -> str:
        """A formatted and sorted string containing the options.

        These are the secondary ones for a flag that has no others (`--no-cache` without
        `--cache`).
        """
        return ", ".join(f"`{i}`" for i in reversed(self.opts or self.secondary_opts))

    @property
    def is_option(self) -> bool:
        """Whether this parameter is an option (as opposed to a positional argument)."""
        return self.param_type_name == "option"

    def to_dict(self) -> dict[str, Any]:
        """Return a dict representation of this param, which can be written as JSON.

        A default like a path or a date becomes text, an enum member its value, and a
        default without a JSON form (a stream, a function) `None`.
        """
        return {f.name: _json_value(getattr(self, f.name)) for f in dataclasses.fields(self)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Param:
        """Create a Param from a dict (as returned by `to_dict`). Unknown keys are ignored."""
        fields = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in fields})
