import argparse
from typing import TYPE_CHECKING, Any

from clinspector.introspect._utils import resolve_command, type_name, usage_width
from clinspector.models import commandinfo, param


if TYPE_CHECKING:
    from collections.abc import Callable


_FLAG_ACTIONS = (
    argparse._StoreTrueAction,
    argparse._StoreFalseAction,
    argparse._StoreConstAction,
    argparse._AppendConstAction,
    argparse._CountAction,
    argparse._HelpAction,
    argparse._VersionAction,
    argparse.BooleanOptionalAction,
)
_MULTIPLE_ACTIONS = (argparse._AppendAction, argparse._AppendConstAction, argparse._ExtendAction)


def _plain_formatter(
    parser: argparse.ArgumentParser,
    formatter_class: type[argparse.HelpFormatter] | None = None,
) -> argparse.HelpFormatter:
    """Return a formatter for `parser` that emits no ANSI color codes, at a fixed width.

    Python 3.14+ colors usage and help on a TTY or with `FORCE_COLOR` set, and argparse
    wraps at the terminal width by default (`COLUMNS`).
    """
    # typeshed's formatter class protocol only declares `prog`
    cls: Callable[..., argparse.HelpFormatter] = formatter_class or parser.formatter_class
    try:
        formatter = cls(prog=parser.prog, width=usage_width())
    except TypeError:  # a custom formatter class without the `width` argument
        formatter = cls(prog=parser.prog)
    if callable(set_color := getattr(formatter, "_set_color", None)):
        set_color(False)
    return formatter


def _expand_help(formatter: argparse.HelpFormatter, action: argparse.Action) -> str | None:
    """Expand format specifiers (`%(default)s`, `%(prog)s`, `%%`, ...) like `--help` does."""
    if not isinstance(action.help, str) or "%" not in action.help:
        return action.help
    try:
        return formatter._expand_help(action)
    except KeyError, TypeError, ValueError:
        return action.help


def _expand_prog(text: str | None, prog: str) -> str | None:
    """Expand `%(prog)s` in a description / epilog, as argparse does."""
    if text and "%(prog)" in text:
        try:
            return text % {"prog": prog}
        except KeyError, TypeError, ValueError:
            return text
    return text


# `type=` functions that fold the case before argparse checks the choices
_CASE_FOLDING_TYPES = (str.lower, str.upper, str.casefold)


def _choices_and_range(action: argparse.Action) -> dict[str, Any]:
    """Return the choices of an action, or a range for `choices=range(a, b)`.

    A contiguous `range` (step 1) is a numeric range: listing `range(1, 65536)` member
    by member would give 65535 choices.
    """
    choices = action.choices
    if choices is None:
        return {"choices": None}
    if isinstance(choices, range) and choices.step == 1 and len(choices):
        return {"choices": None, "min_value": choices.start, "max_value": choices.stop - 1}
    return {
        "choices": [str(c) for c in choices],
        "case_sensitive": action.type not in _CASE_FOLDING_TYPES,
    }


def _flag_value(action: argparse.Action) -> Any:
    """Return the value a flag action stores (`const` of `store_const` / `append_const`)."""
    if isinstance(action, argparse.BooleanOptionalAction):
        return True
    # store_true / store_false are store_const actions with `const=True` / `False`
    if isinstance(action, argparse._StoreConstAction | argparse._AppendConstAction):
        return action.const
    return None if action.nargs == 0 else False  # `None`: a flag, but its value isn't known


def _parse_action(action: argparse.Action, formatter: argparse.HelpFormatter) -> param.Param:
    """Convert an argparse `Action` into a `Param`."""
    opts = list(action.option_strings)
    secondary_opts: list[str] = []
    if isinstance(action, argparse.BooleanOptionalAction):
        secondary_opts = [o for o in opts if o.startswith("--no-")]
        opts = [o for o in opts if o not in secondary_opts]
    hidden = action.help == argparse.SUPPRESS
    return param.Param(
        name=action.dest,
        param_type_name="option" if action.option_strings else "argument",
        metavar=" ".join(action.metavar) if isinstance(action.metavar, tuple) else action.metavar,
        help=None if hidden else _expand_help(formatter, action),
        hidden=hidden,
        default=None if action.default == argparse.SUPPRESS else action.default,
        opts=opts,
        secondary_opts=secondary_opts,
        nargs=1 if action.nargs is None else action.nargs,
        required=action.required,
        is_flag=isinstance(action, _FLAG_ACTIONS),
        count=isinstance(action, argparse._CountAction),
        multiple=isinstance(action, _MULTIPLE_ACTIONS),
        flag_value=_flag_value(action),
        **_choices_and_range(action),
        type=type_name(action.type),
        deprecated=bool(getattr(action, "deprecated", False)),  # not in typeshed yet
    )


def _usage(parser: argparse.ArgumentParser) -> str:
    formatter = _plain_formatter(parser)
    formatter.add_usage(parser.usage, parser._actions, parser._mutually_exclusive_groups)
    return formatter.format_help().strip().removeprefix("usage: ")


def parse(
    parser: argparse.ArgumentParser,
    name: str | None = None,
    help_text: str | None = None,
    deprecated: bool = False,
) -> commandinfo.CommandInfo:
    """Recursively parse an ArgumentParser instance and return a `CommandInfo` object.

    Args:
        parser: The parser to inspect.
        name: The command name (defaults to the parser's `prog`).
        help_text: Help text used if the parser has no description (subparser help).
        deprecated: Whether the command is marked as deprecated.
    """
    subcommands: dict[str, commandinfo.CommandInfo] = {}
    params: list[param.Param] = []
    # The base formatter: subclasses like `ArgumentDefaultsHelpFormatter` append text.
    formatter = _plain_formatter(parser, argparse.HelpFormatter)
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            params.append(_parse_action(action, formatter))
            continue
        helps = {a.dest: _expand_help(formatter, a) for a in action._choices_actions}
        deprecated_names = getattr(action, "_deprecated", set())
        seen: set[int] = set()
        for sub_name, subparser in action.choices.items():
            if id(subparser) in seen:  # aliases point to the same parser
                continue
            seen.add(id(subparser))
            subcommands[sub_name] = parse(
                subparser,
                name=sub_name,
                help_text=helps.get(sub_name),
                deprecated=sub_name in deprecated_names,
            )
    func: Any = parser.get_default("func")
    return commandinfo.CommandInfo(
        name=name or parser.prog,
        description=_expand_prog(parser.description, parser.prog) or help_text or "",
        usage=_usage(parser),
        params=params,
        subcommands=subcommands,
        epilog=_expand_prog(parser.epilog, parser.prog),
        deprecated=deprecated,
        callback=func if callable(func) else None,
    )


def get_info(
    instance: argparse.ArgumentParser,
    command: str | None = None,
) -> commandinfo.CommandInfo:
    """Return a `CommandInfo` object for command of given instance.

    Args:
        instance: A `ArgumentParser` instance
        command: The command to get info for. (also accepts dot notation for subcommands)
    """
    return resolve_command(parse(instance), command)
