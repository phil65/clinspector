"""Module for generating Cleo CLI implementations from CommandInfo objects."""

from typing import TYPE_CHECKING, Any, ClassVar

from cleo.application import Application
from cleo.commands.command import Command
from cleo.helpers import argument, option
from cleo.io.inputs.argument import Argument

from clinspector.models.commandinfo import is_positional
from clinspector.synthesis import is_help_param, stored_value


if TYPE_CHECKING:
    from cleo.io.inputs.option import Option

    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param
    from clinspector.synthesis import Handler


# options that the cleo Application has itself
_APP_OPTIONS = {"help", "quiet", "verbose", "version", "ansi", "no-ansi", "no-interaction"}
_APP_SHORTCUTS = {"h", "q", "v", "vv", "vvv", "V", "n"}


def _long_name(param: Param) -> str | None:
    """Return the name of an option for Cleo, `None` if only the Application has it."""
    opts = param.opts or param.secondary_opts
    names = [o[2:] for o in opts if o.startswith("--")] or [param.name]
    return next((name for name in names if name not in _APP_OPTIONS), None)


def _params(cmd_info: CommandInfo) -> list[Param]:
    """Return the params without those that the cleo Application adds itself."""
    return [
        p for p in cmd_info.params if not is_help_param(p) and (is_positional(p) or _long_name(p))
    ]


def _param_to_config(param: Param) -> tuple[Argument | Option, dict[str, str]]:
    """Convert a Param to Cleo argument/option configuration."""
    if not is_positional(param):  # It's an option
        long_name = _long_name(param) or param.name
        opts = param.opts or param.secondary_opts
        shorts = [o[1:] for o in opts if o.startswith("-") and not o.startswith("--")]
        shorts = [s for s in shorts if s not in _APP_SHORTCUTS]
        is_flag = param.is_flag or param.count
        default = None if is_flag else param.default
        if param.multiple and default is not None:
            default = list(default) if isinstance(default, list | tuple) else [default]
        return (
            option(
                long_name=long_name,
                short_name="|".join(shorts) or None,
                description=param.help,
                flag=is_flag,
                value_required=not is_flag,
                multiple=param.multiple,
                default=default,
            ),
            {"option": long_name},
        )

    # It's an argument
    default = None if param.required else param.default
    if param.multiple and default is not None:
        default = list(default) if isinstance(default, list | tuple) else [default]
    return (
        argument(
            name=param.name,
            description=param.help,
            optional=not param.required,
            multiple=param.multiple,
            default=default,
        ),
        {"argument": param.name},
    )


def _option_value(param: Param, value: Any) -> Any:
    """Return what the option `param` stands for, `value` is what Cleo has for it."""
    if not param.is_flag or param.count or (param.opts and param.secondary_opts):
        return value
    stored = stored_value(param)
    if value:
        return stored
    return False if stored is True and param.default is None else param.default


def _create_command_class(
    cmd_info: CommandInfo,
    name: str | None = None,
    handler: Handler | None = None,
) -> type[Command]:
    """Create a Cleo Command class from a CommandInfo object."""
    args: list[Argument] = []
    opts: list[Option] = []
    params = _params(cmd_info)
    param_getters: list[dict[str, str]] = []

    for param in params:
        config, getter = _param_to_config(param)
        param_getters.append(getter)
        if isinstance(config, Argument):
            args.append(config)
        else:
            opts.append(config)

    # Create the command class
    class DynamicCommand(Command):
        arguments: ClassVar[list[Argument]] = args  # type: ignore[misc]
        options: ClassVar[list[Option]] = opts  # type: ignore[misc]

        def handle(self) -> int:
            """Execute the command."""
            values = {}
            for param, getter in zip(params, param_getters):
                if "argument" in getter:
                    values[param.name] = self.argument(getter["argument"])
                else:
                    values[param.name] = _option_value(param, self.option(getter["option"]))

            result = handler(cmd_info, values) if handler else None
            return result if isinstance(result, int) else 0

    DynamicCommand.name = name or cmd_info.name
    DynamicCommand.description = cmd_info.description or ""
    DynamicCommand.hidden = cmd_info.hidden
    return DynamicCommand


def create_app(cmd_info: CommandInfo, handler: Handler | None = None) -> Application:
    """Create a Cleo Application from a CommandInfo object.

    Nested subcommands are registered with space-separated names (`"group sub"`).

    Args:
        cmd_info: The CommandInfo object to convert
        handler: Called with the invoked command's info and its parsed values.
                 An integer return value is used as exit code.

    Returns:
        A Cleo Application with all commands and subcommands
    """
    app = Application(name=cmd_info.name, version="1.0.0")

    # Create default command if main command has parameters
    if _params(cmd_info):
        app.add(_create_command_class(cmd_info, handler=handler)())

    # Add all subcommands recursively
    def add_commands(commands: dict[str, CommandInfo], prefix: str = "") -> None:
        for name, subcmd in commands.items():
            full_name = f"{prefix}{name}"
            app.add(_create_command_class(subcmd, name=full_name, handler=handler)())
            if subcmd.subcommands:
                add_commands(subcmd.subcommands, prefix=f"{full_name} ")

    add_commands(cmd_info.subcommands)
    return app
