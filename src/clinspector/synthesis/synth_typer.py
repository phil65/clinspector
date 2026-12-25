"""Module for generating Typer CLI implementations from CommandInfo objects."""

import inspect
from typing import TYPE_CHECKING, Any, Literal

import typer

from clinspector.models.commandinfo import is_positional
from clinspector.synthesis import (
    identifiers,
    is_constant,
    is_help_param,
    merge_values,
    option_decls,
    stored_value,
)


if TYPE_CHECKING:
    from collections.abc import Callable

    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param
    from clinspector.synthesis import Handler


def _annotation(param: Param) -> Any:
    """Return a type annotation matching the given param."""
    if param.count:
        return int
    if param.is_flag:
        return bool
    base: Any = Literal[tuple(param.choices)] if param.choices else str  # ty: ignore[invalid-type-form]
    if param.multiple or param.nargs == -1:
        return list[base]
    if isinstance(param.nargs, int) and param.nargs > 1:
        return tuple[(base,) * param.nargs]  # ty: ignore[invalid-type-form]
    return base


def _is_switch(param: Param, shared_name: bool) -> bool:
    """Whether the app only has to know if the flag was given (see `_create_callback`).

    Typer's own flags are for bools, and for options that don't share their name.
    """
    is_single = param.is_flag and not param.count and not (param.opts and param.secondary_opts)
    return is_constant(param) or (is_single and shared_name)


def _typer_param(param: Param, is_switch: bool) -> Any:
    """Return a `typer.Option` / `typer.Argument` for the given param."""
    default = ... if param.required else param.default
    if not is_positional(param):
        if param.count and default is None:
            default = 0
        if param.is_flag and not param.count and default is None:
            default = False
        decls = option_decls(param)
        if is_switch:
            default = ... if param.required else False
            decls = param.opts or param.secondary_opts
        elif param.is_flag and param.opts and not param.count and stored_value(param) is False:
            decls = [f" /{o}" for o in param.opts]  # typer's flags store `True` otherwise
        return typer.Option(
            default,
            *decls,
            help=param.help,
            hidden=param.hidden,
            envvar=param.envvar,
            metavar=param.metavar,
            count=param.count,
        )
    return typer.Argument(default, help=param.help, hidden=param.hidden, metavar=param.metavar)


def _create_callback(cmd_info: CommandInfo, handler: Handler | None) -> Callable[..., Any]:
    """Create a callback function with a signature matching the command's params."""
    params = [p for p in cmd_info.params if not is_help_param(p)]
    param_names = [p.name for p in params]
    names = identifiers(param_names)
    switches = [_is_switch(p, param_names.count(p.name) > 1) for p in params]
    signature = [
        inspect.Parameter(
            name=name,
            kind=inspect.Parameter.KEYWORD_ONLY,
            default=_typer_param(p, is_switch),
            annotation=_annotation(p),
        )
        for p, name, is_switch in zip(params, names, switches)
    ]

    def callback(**kwargs: Any) -> Any:
        if not handler:
            return None
        values = [
            (stored_value(p) if kwargs[name] else p.default) if is_switch else kwargs[name]
            for p, name, is_switch in zip(params, names, switches)
        ]
        return handler(cmd_info, merge_values(zip(params, values)))

    callback.__signature__ = inspect.Signature(signature)  # ty: ignore[missing-attribute]
    callback.__name__ = cmd_info.name.replace("-", "_") or "main"
    callback.__doc__ = cmd_info.description
    return callback


def _add_command(
    app: typer.Typer, name: str, cmd_info: CommandInfo, handler: Handler | None
) -> None:
    app.command(
        name=name or None,
        help=cmd_info.description,
        hidden=cmd_info.hidden,
        deprecated=cmd_info.deprecated,
        epilog=cmd_info.epilog,
    )(_create_callback(cmd_info, handler))


def create_app(cmd_info: CommandInfo, handler: Handler | None = None) -> typer.Typer:
    """Create a Typer app from a CommandInfo object.

    Args:
        cmd_info: The CommandInfo object to convert
        handler: Called with the invoked (sub)command's info and its parsed values.
                 The root command is invoked before subcommands, as usual for typer.

    Returns:
        A Typer application with all commands and subcommands
    """
    app = typer.Typer(name=cmd_info.name, help=cmd_info.description, no_args_is_help=True)
    if not cmd_info.subcommands:
        _add_command(app, cmd_info.name, cmd_info, handler)
        return app

    # also without params: typer drops the name of an only subcommand if there's no callback
    app.callback()(_create_callback(cmd_info, handler))

    # Add all subcommands recursively
    for name, subcmd in cmd_info.subcommands.items():
        if subcmd.subcommands:
            app.add_typer(create_app(subcmd, handler), name=name, hidden=subcmd.hidden)
        else:
            _add_command(app, name, subcmd, handler)

    return app
