import argparse
import dataclasses
import enum
import os
import re
import subprocess
from typing import TYPE_CHECKING, Any

from clinspector.models.param import Param


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list | tuple) else [value]


def value_text(p: Param, value: Any) -> str:
    """Return `value` as given on the command line: for an enum member, the choice it stands for."""
    if not isinstance(value, enum.Enum):
        return str(value)
    # typer and cappa take the value, click the name, cyclopts the name as `dark-red`
    texts = (str(value.value), value.name, value.name.lower().replace("_", "-"))
    if not p.choices:
        return texts[0]
    return next((text for text in texts if text in p.choices), str(value))


def is_positional(p: Param) -> bool:
    """Whether `p` is given by position: an argument, or an option without a name."""
    return not p.is_option or not (p.opts or p.secondary_opts)


def _takes_one_value(p: Param) -> bool:
    return p.nargs in (1, "?", None)


def _is_open_ended(p: Param) -> bool:
    """Whether `p` is an option taking any number of values (argparse's `nargs="+"`)."""
    return not is_positional(p) and p.nargs in (-1, "*", "+", argparse.REMAINDER)


def _is_flag_value(value: Any, flag_value: Any) -> bool:
    """Whether `value` is `flag_value`, also if converted (`type=int`, a path, an enum)."""
    if isinstance(value, enum.Enum) and flag_value in (value.name, value.value):
        return True
    return bool(value == flag_value) or str(value) == str(flag_value)


def _has_dash(word: str, opts: list[str]) -> bool:
    """Whether `word` starts like an option of a command with the options `opts`."""
    return len(word) > 1 and word[0] in {"-", *(o[0] for o in opts)}


def _is_negative_number(word: str, opts: list[str]) -> bool:
    """Whether `word` can only be a number (there's no option like `-1`)."""
    is_number = re.fullmatch(r"-\d+(\.\d+)?", word) is not None
    return is_number and not any(o[1:2].isdigit() for o in opts)


def _joined(p: Param, value: str) -> str:
    """Return the option `p` and a value with a leading dash as one word."""
    if p.value_optional and len(value) > 1:
        # click never takes such a word as the value here, not even in `--opt=value`
        msg = f"{value!r} can't be passed to {p.opts[0]!r}: the value of this option is optional"
        raise ValueError(msg)
    if long := next((o for o in p.opts if len(o) > 2), None):  # noqa: PLR2004
        return f"{long}={value}"
    if "=" in value:  # cappa splits `-xVALUE` at the `=`
        msg = f"{value!r} can't be passed to {p.opts[0]!r}: the option has no long form"
        raise ValueError(msg)
    return f"{p.opts[0]}{value}"


def _stores_value(p: Param, value: Any, shared_name: bool) -> bool:
    """Whether giving the flag `p` sets its parameter to `value`."""
    if shared_name:  # feature switches (`--upper` / `--lower`) and `--x` / `--no-x` pairs
        return _is_flag_value(value, p.flag_value)
    if p.flag_value is False:  # inverted flag (`--no-cache`)
        return not value
    if p.flag_value is None or p.flag_value is True:  # `None` if unknown (e.g. a parsed help text)
        return bool(value)
    return value is True or _is_flag_value(value, p.flag_value)


def _option_parts(p: Param, value: Any, shared_name: bool, opts: list[str]) -> list[str]:
    """Return the command line parts that set the option `p` to `value`.

    Args:
        p: The option.
        value: The value to set.
        shared_name: Whether other params have the same name.
        opts: All options of the command.
    """
    values = _as_list(value)
    if p.count:
        return p.opts[:1] * int(value)
    if p.is_flag and p.secondary_opts:
        return p.opts[:1] if value else p.secondary_opts[:1]
    if p.is_flag:
        return p.opts[:1] * sum(_stores_value(p, v, shared_name) for v in values)
    if _takes_one_value(p):
        parts: list[str] = []
        for v in (value_text(p, value) for value in values):
            # cleo doesn't take a separate `-` as value either
            parts += [_joined(p, v)] if v == "-" or _has_dash(v, opts) else [p.opts[0], v]
        return parts
    # all values follow the option; a list of lists gives the option several times
    nested = p.multiple and all(isinstance(v, list | tuple) for v in values)
    occurrences = values if nested else [values]
    parts = []
    for words in ([value_text(p, v) for v in occurrence] for occurrence in occurrences):
        if len(words) == 1 and _has_dash(words[0], opts):
            parts.append(_joined(p, words[0]))
            continue
        if _is_open_ended(p):
            for word in words:
                if _has_dash(word, opts) and not _is_negative_number(word, opts):
                    msg = f"{word!r} can't be passed to {p.opts[0]!r} together with other values"
                    raise ValueError(msg)
        if words:
            parts += [p.opts[0], *words]
    return parts


@dataclasses.dataclass
class CommandInfo:
    """Framework-independent description of a CLI command and its subcommands."""

    name: str
    """The name of the command."""
    description: str = ""
    """A description for this command."""
    usage: str = ""
    """A formatted string containing a formatted "usage string" (placeholder example)"""
    subcommands: dict[str, CommandInfo] = dataclasses.field(default_factory=dict)
    """A command-name->CommandInfo mapping containing all subcommands."""
    deprecated: bool = False
    """Whether this command is deprecated."""
    epilog: str | None = None
    """Epilog for this command."""
    hidden: bool = False
    """Whether this command is hidden."""
    callback: Callable[..., Any] | None = dataclasses.field(default=None, repr=False, compare=False)
    """The framework callback for this command (not part of `to_dict` / comparisons)."""
    params: list[Param] = dataclasses.field(default_factory=list)
    """A list of Params for this command."""
    aliases: list[str] = dataclasses.field(default_factory=list)
    """Other names of this command in its parent (known for Cappa, Cleo, Cyclopts and argparse)."""
    _parent: CommandInfo | None = dataclasses.field(default=None, repr=False, compare=False)
    """Reference to parent command (internal use)."""

    def __post_init__(self) -> None:
        """Set parent references for all subcommands."""
        for subcmd in self.subcommands.values():
            subcmd._parent = self

    def __getitem__(self, name: str) -> CommandInfo:
        """Get a subcommand by name or alias."""
        aliases = {alias: sub for sub in self.subcommands.values() for alias in sub.aliases}
        subcmd = (aliases | self.subcommands)[name]
        subcmd._parent = self  # Ensure parent is set (subcommands may be added later)
        return subcmd

    def walk(self) -> Iterator[CommandInfo]:
        """Iterate over this command and all (nested) subcommands, depth-first."""
        yield self
        for name in self.subcommands:
            yield from self[name].walk()

    def to_dict(self) -> dict[str, Any]:
        """Return a dict representation of this command tree (without callbacks)."""
        return {
            "name": self.name,
            "description": self.description,
            "usage": self.usage,
            "deprecated": self.deprecated,
            "epilog": self.epilog,
            "hidden": self.hidden,
            "aliases": self.aliases,
            "params": [p.to_dict() for p in self.params],
            "subcommands": {k: v.to_dict() for k, v in self.subcommands.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CommandInfo:
        """Create a command tree from a dict (as returned by `to_dict`)."""
        return cls(
            name=data["name"],
            description=data.get("description", ""),
            usage=data.get("usage", ""),
            deprecated=data.get("deprecated", False),
            epilog=data.get("epilog"),
            hidden=data.get("hidden", False),
            aliases=data.get("aliases", []),
            params=[Param.from_dict(p) for p in data.get("params", [])],
            subcommands={k: cls.from_dict(v) for k, v in data.get("subcommands", {}).items()},
        )

    @property
    def full_path(self) -> list[str]:
        """Get the full command path as a list of command parts."""
        path: list[str] = []
        current: CommandInfo | None = self

        # Walk up the parent chain
        while current:
            if current.name:
                path.insert(0, current.name)
            current = current._parent

        return path

    @property
    def full_command(self) -> str:
        """Get the full command string including all parents."""
        return " ".join(self.full_path)

    def execute_callback(self, **kwargs: Any) -> Any:
        """Execute this command's callback with the given arguments.

        Args:
            **kwargs: Arguments to pass to the callback

        Returns:
            Result of the callback function

        Raises:
            ValueError: If the command has no callback
        """
        if not self.callback:
            msg = f"Command '{self.full_command}' has no callback"
            raise ValueError(msg)

        return self.callback(**kwargs)

    def build_cli_command(self, args: dict[str, Any] | None = None) -> list[str]:
        """Build the command line parts for execution.

        List / tuple values are repeated for options (`--opt a --opt b`), unless the option
        takes several values at once (`--opt a b`), and expanded for arguments. Integer
        values for counting flags repeat the flag, False for flags with secondary options
        (`--x/--no-x`) emits the secondary one. Other flags are emitted if they store the
        given value (`Param.flag_value`).

        Options come before arguments: some commands pass on everything after their first
        argument (`ssh host ls -l`). Values with a leading dash (negative numbers, file names)
        are passed as `--opt=value`, for arguments after a `--`.

        Args:
            args: Dictionary of parameter name to value mappings

        Returns:
            List of command parts ready for subprocess execution

        Raises:
            ValueError: If the app has no name, an argument before a given one is missing, or
                there's no way to pass a value with a leading dash
        """
        root = self
        while root._parent:
            root = root._parent
        if not root.name:  # the first word would be a subcommand, which can be a program as well
            msg = "The app has no name, set `name` of its root command to the program's name"
            raise ValueError(msg)
        args = args or {}
        names = [p.name for p in self.params]
        options: list[str] = []
        arguments: list[str] = []
        separate = False
        remainder: Param | None = None  # an `argparse.REMAINDER` given as first argument
        opts = [o for p in self.params if p.is_option for o in (*p.opts, *p.secondary_opts) if o]
        missing: Param | None = None  # an argument without a value
        for p in self.params:
            value = args.get(p.name)
            if value is None or (is_positional(p) and not _as_list(value)):
                if is_positional(p) or p.allow_positional:
                    missing = p
                continue
            if is_positional(p):
                # `missing` would get the value, or the first one of several (`[OUT] FILES...`)
                several = p.nargs in (-1, "+") and len(_as_list(value)) > 1
                if missing and (not p.required or (several and _takes_one_value(missing))):
                    msg = f"{p.name!r} can't be given without {missing.name!r}, which comes first"
                    raise ValueError(msg)
                new = [value_text(p, v) for v in _as_list(value)]
                is_remainder = p.nargs == argparse.REMAINDER
                if is_remainder and not arguments:
                    remainder = p
                arguments += new
                # a remainder takes everything after its first word
                separate |= any(_has_dash(v, opts) for v in (new[:1] if is_remainder else new))
            else:
                new = _option_parts(p, value, names.count(p.name) > 1, opts)
                options += new
                # the option would take the arguments following it as well
                separate |= _is_open_ended(p)
        if separate and remainder:  # argparse would add the `--` to the values
            msg = f"The values of {remainder.name!r} can't be separated from the options"
            raise ValueError(msg)
        separator = ["--"] if separate and arguments else []
        return [*self.full_path, *options, *separator, *arguments]

    def execute_cli(
        self,
        args: dict[str, Any] | None = None,
        capture_output: bool = False,
        check: bool = True,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Execute this command as a CLI process.

        Args:
            args: Dictionary of parameter name to value mappings
            capture_output: Whether to capture stdout/stderr
            check: Whether to raise exception if command fails
            env: Environment variables to set for the process, on top of the
                 current environment

        Returns:
            Completed process with results

        Raises:
            ValueError: If the app has no name, an argument before a given one is missing, or
                there's no way to pass a value with a leading dash
            subprocess.CalledProcessError: If check=True and process returns non-zero
        """
        cmd_parts = self.build_cli_command(args)
        return subprocess.run(
            cmd_parts,
            text=True,
            capture_output=capture_output,
            check=check,
            env={**os.environ, **env} if env is not None else None,
        )
