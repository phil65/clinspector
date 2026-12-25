"""Module for generating Cappa CLI implementations from CommandInfo objects."""

import dataclasses
import functools
import operator
from typing import TYPE_CHECKING, Annotated, Any, Literal, get_origin

import cappa

from clinspector.synthesis import identifiers, is_constant, is_help_param, stored_value


if TYPE_CHECKING:
    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param
    from clinspector.synthesis import Handler


def _class_name(name: str) -> str:
    parts = name.replace("-", " ").replace("_", " ").split()
    return "".join(p.capitalize() for p in parts) or "Command"


def _annotation(param: Param) -> Any:
    if param.count:
        return int
    if is_constant(param):
        kind = type(stored_value(param))
        return kind if kind in (str, int, float) else object
    if param.is_flag:
        return bool
    base: Any = Literal[tuple(param.choices)] if param.choices else str  # ty: ignore[invalid-type-form]
    if param.multiple or param.nargs == -1:
        return list[base]
    if isinstance(param.nargs, int) and param.nargs > 1:
        return tuple[(base,) * param.nargs]  # ty: ignore[invalid-type-form]
    return base


def _shared_annotation(params: list[Param]) -> Any:
    """Return an annotation for the values of all `params`.

    Cappa converts and checks the value of a field in the same way for all its options.
    """
    annotations = {_annotation(p) for p in params}
    if len(annotations) == 1:
        return annotations.pop()
    if all(a is str or get_origin(a) is Literal for a in annotations):
        # `--color WHEN` and `--no-color`, which stands for one of the choices
        choices = [c for p in params for c in p.choices or [stored_value(p) if p.is_flag else None]]
        if None not in choices:
            return Literal[tuple(choices)]  # ty: ignore[invalid-type-form]
    return object


def _default(params: list[Param]) -> Any:
    if all(p.required for p in params):
        return dataclasses.MISSING
    param = next((p for p in params if p.default is not None), params[0])
    default = param.default
    if default is None:
        if param.count:
            return 0
        if param.is_flag and not is_constant(param):
            return False
        if not (param.multiple or param.nargs == -1):
            return None
        default = []
    if isinstance(default, list | tuple | set | dict):
        # dataclasses reject mutable defaults; copy the value for every instance
        factory = dict if isinstance(default, dict) else list
        return dataclasses.field(default_factory=functools.partial(factory, default))
    return default


def _create_arg(param: Param, shared_name: bool) -> cappa.Arg[Any]:
    opts = param.opts or param.secondary_opts
    shorts = [o for o in opts if o.startswith("-") and not o.startswith("--")]
    longs = [o for o in opts if o.startswith("--")]
    arg_kwargs: dict[str, Any] = {"help": param.help, "hidden": param.hidden}
    if opts:
        arg_kwargs["short"] = shorts or False
        arg_kwargs["long"] = longs or False
    if is_constant(param):
        value = stored_value(param)
        arg_kwargs |= {"action": lambda: value, "num_args": 0}
    elif param.is_flag and not param.count and stored_value(param) is False:
        arg_kwargs["action"] = cappa.ArgAction.store_false
    elif param.is_flag and not param.count and shared_name:
        arg_kwargs["action"] = cappa.ArgAction.store_true
    if param.count:
        arg_kwargs["count"] = True
    if param.deprecated:
        arg_kwargs["deprecated"] = True
    if param.envvar:
        arg_kwargs["default"] = cappa.Env(param.envvar)
    return cappa.Arg(**arg_kwargs)


def _create_field(name: str, params: list[Param]) -> tuple[str, Any, Any]:
    """Create a `make_dataclass` field spec for the parameters of one name."""
    annotation = _shared_annotation(params)
    default = _default(params)
    if default is None:
        annotation |= None
    hint = Annotated[annotation, *(_create_arg(p, len(params) > 1) for p in params)]
    if isinstance(default, dataclasses.Field):
        return name, hint, default
    return name, hint, dataclasses.field(default=default)


def _has_default(field: dataclasses.Field[Any]) -> bool:
    return (
        field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING
    )


def create_class(cmd_info: CommandInfo, handler: Handler | None = None) -> type[Any]:
    """Create a Cappa command class (a dataclass) from a CommandInfo object.

    Subcommands become nested command classes, collected in a `subcommand` field. Fields are
    called like the params, `dry_run` or `from_` for names that Python doesn't allow. Options
    with the same name (`--upper` / `--lower`) share a field and can't be given together.

    Args:
        cmd_info: The CommandInfo object to convert
        handler: Called by `cappa.invoke` with the invoked command's info and its
                 parsed values.

    Returns:
        A dataclass decorated with cappa.command
    """
    params: dict[str, list[Param]] = {}
    for param in cmd_info.params:
        if not is_help_param(param):
            params.setdefault(param.name, []).append(param)
    names = identifiers(params, reserved=["subcommand"] if cmd_info.subcommands else [])
    fields = [_create_field(name, group) for name, group in zip(names, params.values())]
    # dataclasses require fields without defaults to come first
    fields.sort(key=lambda f: _has_default(f[2]))
    if cmd_info.subcommands:
        sub_classes = [create_class(sub, handler) for sub in cmd_info.subcommands.values()]
        union = functools.reduce(operator.or_, sub_classes)
        hint = Annotated[union, cappa.Subcommand()]  # ty: ignore[invalid-type-form]
        fields.insert(0, ("subcommand", hint, dataclasses.field()))

    cls = dataclasses.make_dataclass(_class_name(cmd_info.name), fields)
    cls.__doc__ = cmd_info.description or None
    invoke = None
    if handler is not None:

        def invoke(command: Any) -> Any:
            values = {param: getattr(command, name) for param, name in zip(params, names)}
            return handler(cmd_info, values)

        invoke.__annotations__ = {"command": cls}  # cappa injects the parsed instance
    return cappa.command(  # ty: ignore[not-callable]
        cls,
        name=cmd_info.name,
        help=cmd_info.description or None,
        hidden=cmd_info.hidden,
        deprecated=cmd_info.deprecated,
        invoke=invoke,
    )
