"""Export `CommandInfo` trees as `clapshim` JSON manifests (schema v1).

The manifest contains everything the native Rust `clapshim` binary needs to:
- Serve `--help`, `--version`, argument validation, and shell tab-completions in ~2-3 ms
  without starting Python.
- Execute valid commands either via direct lazy function dispatch (when safe) or via
  lossless pass-through `exec` of the original Python entrypoint.
"""

from annotationlib import Format
from dataclasses import dataclass, field
from decimal import Decimal
import dis
import enum
import importlib
import importlib.metadata
import inspect
import json
import math
import numbers
import os
import pathlib
import re
import shutil
import subprocess
import sys
from types import CodeType
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin

from clinspector.introspect import get_cmd_info
from clinspector.introspect.help_text import parse_help_text
from clinspector.models.param import Param
from clinspector.synthesis import is_help_param


if TYPE_CHECKING:
    from collections.abc import Callable

    from clinspector.models.commandinfo import CommandInfo

SCHEMA_VERSION = 1

_JSON_PRIMITIVES = (str, int, float, bool, type(None))
_DIRECT_SIMPLE_TYPES = (str, int, float, bool)
_PASSTHROUGH_PARAM_TYPE_NAMES = {"Context", "CallbackParam", "IO", "Input", "Output"}
# Click types whose values clapshim checks and converts itself
_PLAIN_CLICK_TYPES = {
    "StringParamType",
    "UnprocessedParamType",
    "IntParamType",
    "FloatParamType",
    "BoolParamType",
    "IntRange",
    "FloatRange",
}
# Bodies of entry point functions that only call the app
_APP_CALLS = ("{0}()", "return {0}()", "sys.exit({0}())", "raise SystemExit({0}())")
_CONTEXT_SETTINGS = ("ignore_unknown_options", "allow_extra_args")


def _json_safe(value: Any) -> Any:
    """Convert a Python default value into a JSON-serializable representation.

    None if there is none, also for lists with such a value.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None  # `Infinity` and `NaN` aren't JSON
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, pathlib.PurePath):
        return str(value)
    if isinstance(value, enum.Enum):
        return _json_safe(value.value)
    if isinstance(value, list | tuple):
        items = [_json_safe(v) for v in value]
        lost = any(i is None and v is not None for i, v in zip(items, value, strict=True))
        return None if lost else items
    # Sentinel defaults such as Click's UNSET or Pydantic/Typer OptionInfo objects.
    return None


def _source_variable(default: Any) -> str | None:
    """Return the environment variable whose value a default is (or has as an item).

    `default=os.environ.get("TOKEN")` belongs to the environment of the export, so the manifest
    doesn't get it. Folders like `os.getcwd()` (`PWD`) are no such values.
    """
    items = default if isinstance(default, list | tuple) else [default]
    texts = {item for item in items if type(item) is str and item}
    for name, value in os.environ.items():
        path = pathlib.Path(value)
        if value in texts and not (path.is_absolute() and path.exists()):
            return name
    return None


def _unwrap_optional(annotation: Any) -> Any:
    """Strip `T | None` / `Optional[T]` down to `T`."""
    origin = get_origin(annotation)
    if origin is Union or str(origin) == "types.UnionType":
        non_none = [a for a in get_args(annotation) if a is not type(None)]
        if len(non_none) == 1:
            return non_none[0]
    return annotation


def _coercion_for_annotation(annotation: Any) -> str | None:  # noqa: PLR0911
    """Return a coercion tag for direct dispatch, or `None` if unsupported.

    Supported tags:
    - `"raw"` (JSON primitive passed through as-is)
    - `"path"` (`pathlib.Path(val)`)
    - `"enum:<module>:<qualname>"` (`EnumCls(val)`)
    - `"list:<inner>"` (coerce each list item)
    """
    if annotation is inspect.Parameter.empty or annotation is Any:
        return "raw"
    # Handle Annotated[T, ...]
    origin = get_origin(annotation)
    if str(origin) in {"typing.Annotated", "<class 'typing.Annotated'>"}:
        args = get_args(annotation)
        if args:
            return _coercion_for_annotation(args[0])
    inner = _unwrap_optional(annotation)
    inner_origin = get_origin(inner)
    if inner_origin is list:  # a tuple would arrive as a list
        args = get_args(inner)
        if not args:
            return "raw"
        item_coercion = _coercion_for_annotation(args[0])
        if item_coercion is None:
            return None
        return "raw" if item_coercion == "raw" else f"list:{item_coercion}"
    if str(inner_origin) == "typing.Literal":
        return "raw" if all(isinstance(a, str) for a in get_args(inner)) else None
    if inner in _DIRECT_SIMPLE_TYPES:
        return "raw"
    if isinstance(inner, type):
        if inner.__name__ in _PASSTHROUGH_PARAM_TYPE_NAMES:
            return None
        if issubclass(inner, pathlib.PurePath):
            return "path"
        if issubclass(inner, enum.Enum) and "<locals>" not in inner.__qualname__:
            return f"enum:{inner.__module__}:{inner.__qualname__}"
    return None


def _is_importable_callable(fn: Callable[..., Any]) -> bool:
    """Return True if `fn` can be imported directly via `module` + `qualname`."""
    module_name = getattr(fn, "__module__", None)
    qualname = getattr(fn, "__qualname__", None)
    if not module_name or not qualname or "<locals>" in qualname:
        return False
    try:
        obj: Any = importlib.import_module(module_name)
        for part in qualname.split("."):
            obj = getattr(obj, part)
    except Exception:  # noqa: BLE001
        return False
    return obj is fn


@dataclass(frozen=True, slots=True)
class _CommandExtra:
    """What the framework's own command object tells beyond its `CommandInfo`."""

    callback: Callable[..., Any] | None = None
    passthrough_reason: str | None = None
    """Why the framework has to parse the parameters, if clapshim can't do it."""
    param_headings: dict[str, str] = field(default_factory=dict)
    context_settings: dict[str, bool] = field(default_factory=dict)
    has_markup: bool = False
    """Whether the help texts are Rich markup (`rich_markup_mode` of Typer)."""
    version_flags: tuple[str, ...] = ()


def _plain_text(markup: str) -> str:
    """Return a help text as Typer shows it: `[bold]` removed, `:rocket:` replaced."""
    try:
        from rich.errors import MarkupError
        from rich.text import Text
    except ImportError:  # Typer prints the texts as they are, too
        return markup
    try:
        return Text.from_markup(markup).plain
    except MarkupError:
        return markup


def _add_version_option(command: dict[str, Any], opts: list[str], *, hidden: bool) -> None:
    """Add a version option which `CommandInfo` doesn't have.

    clapshim answers `--version` with the version of the distribution if the manifest has no such
    option, and leaves it to the program otherwise.
    """
    known = {opt for p in command["params"] for opt in (*p["opts"], *p["secondary_opts"])}
    if opts := [opt for opt in opts if opt not in known]:
        param = Param(
            name="program_version",
            help="Display application version.",
            opts=opts,
            is_flag=True,
            flag_value=True,
            is_eager=True,
            expose_value=False,
            hidden=hidden,
        )
        command["params"].append(_param_to_manifest(param))


def _extract_param_headings(cmd: Any) -> dict[str, str]:
    headings: dict[str, str] = {}
    if cmd is None:
        return headings
    for p in getattr(cmd, "params", []):
        pname = getattr(p, "name", None)
        panel = getattr(p, "rich_help_panel", None) or getattr(p, "help_heading", None)
        if pname and isinstance(panel, str) and panel.strip():
            headings[pname] = panel.strip()
    return headings


def _collect_command_extras(
    instance: Any, info: CommandInfo
) -> dict[tuple[str, ...], _CommandExtra]:
    """Map command path tuples to details of the Typer, Click or Cyclopts command."""
    result: dict[tuple[str, ...], _CommandExtra] = {}
    if hasattr(instance, "registered_commands") and hasattr(instance, "registered_groups"):
        from typer.main import get_command

        _collect_click_extras(get_command(instance), (), result)
    elif hasattr(instance, "params") and hasattr(instance, "get_params"):
        _collect_click_extras(instance, (), result)
    elif hasattr(instance, "assemble_argument_collection"):
        _collect_cyclopts_extras(instance, info, (), result)
    return result


def _collect_click_extras(
    cmd: Any,
    prefix: tuple[str, ...],
    out: dict[tuple[str, ...], _CommandExtra],
) -> None:
    subcommands = getattr(cmd, "commands", None)
    settings = getattr(cmd, "context_settings", None) or {}
    reasons = (_click_param_passthrough_reason(p, cmd) for p in getattr(cmd, "params", []))
    out[prefix] = _CommandExtra(
        callback=getattr(cmd, "callback", None),
        passthrough_reason=next((r for r in reasons if r), None),
        param_headings=_extract_param_headings(cmd),
        has_markup=getattr(cmd, "rich_markup_mode", None) == "rich",
        context_settings={
            # groups always allow extra arguments: the subcommand and its arguments
            name: bool(settings.get(name, subcommands is None and getattr(cmd, name, False)))
            for name in _CONTEXT_SETTINGS
        },
    )
    for name, sub in (subcommands or {}).items():
        _collect_click_extras(sub, (*prefix, name), out)


def _click_param_passthrough_reason(p: Any, cmd: Any) -> str | None:
    if getattr(p, "callback", None) is not None:
        return "option has parameter callback"
    if descriptor := getattr(p, "type_descriptor", None):  # typer >= 0.29
        info = descriptor.parameter_info
        plain = (
            info.parser is None
            and info.path_type is None
            and not _has_path_checks(info)
            and not _has_validators(descriptor.validation_annotation)
        )
    else:
        plain = _is_plain_click_type(p.type)
        if plain and getattr(p.type, "type", None) not in {None, str}:
            # `path_type=Path`: clapshim converts according to the annotation
            plain = _is_annotated(cmd.callback, p.name)
    if plain:
        return None
    return f"value of parameter '{p.name}' is converted or validated by the framework"


def _has_validators(annotation: Any) -> bool:
    """Whether an annotation has metadata (`Annotated`) that Typer gives to Pydantic."""
    metadata = getattr(annotation, "__metadata__", ())
    if any(not isinstance(m, str) and type(m).__name__ != "Doc" for m in metadata):
        return True
    return any(_has_validators(arg) for arg in get_args(annotation))


def _is_annotated(fn: Callable[..., Any], name: str) -> bool:
    try:
        return name in inspect.get_annotations(inspect.unwrap(fn), format=Format.FORWARDREF)
    except Exception:  # noqa: BLE001
        return False


def _is_plain_click_type(click_type: Any) -> bool:
    cls = type(click_type)
    if cls.__module__.partition(".")[0] not in {"click", "typer"}:
        return False
    if cls.__name__ == "Choice":  # click passes the choice itself, clapshim its name
        return all(type(c) is str for c in click_type.choices)
    if cls.__name__ in {"Path", "TyperPath"}:
        return not _has_path_checks(click_type)
    return cls.__name__ in _PLAIN_CLICK_TYPES


def _has_path_checks(info: Any) -> bool:
    """Whether a click `Path` type (or typer's options for one) does more than convert."""
    return (
        info.exists
        or not info.file_okay
        or not info.dir_okay
        or info.writable
        or info.resolve_path
        or getattr(info, "executable", False)
    )


def _collect_cyclopts_extras(
    app: Any,
    info: CommandInfo,
    prefix: tuple[str, ...],
    out: dict[tuple[str, ...], _CommandExtra],
    *,
    has_config: bool = False,
) -> None:
    has_config = has_config or bool(app.config)  # subcommands inherit it
    out[prefix] = _CommandExtra(
        callback=app.default_command,
        passthrough_reason="values can come from the config of the app"
        if has_config
        else _cyclopts_passthrough_reason(app),
        version_flags=tuple(app.version_flags),
    )
    for name, sub_info in info.subcommands.items():
        try:
            _collect_cyclopts_extras(
                app[name], sub_info, (*prefix, name), out, has_config=has_config
            )
        except Exception:  # noqa: BLE001 (e.g. a lazy command that can't be imported)
            continue


def _cyclopts_passthrough_reason(app: Any) -> str | None:
    if app.default_command is None:
        return None
    arguments = app.assemble_argument_collection()
    if app.validator or any(group.validator for group in arguments.groups):
        return "parameters are validated by the framework"
    for argument in arguments:
        parameter = argument.parameter
        if parameter.converter is not None or not _is_exported_range(parameter.validator):
            name = argument.field_info.name
            return f"value of parameter '{name}' is converted or validated by the framework"
    return None


def _is_exported_range(validators: Any) -> bool:
    """Whether cyclopts validators are nothing but one range, which the manifest contains."""
    from cyclopts.validators import Number

    if not validators:
        return True
    return (
        len(validators) == 1 and isinstance(validators[0], Number) and validators[0].modulo is None
    )


def _passthrough(reason: str) -> dict[str, Any]:
    return {"mode": "passthrough", "reason": reason}


def _analyze_direct_dispatch(  # noqa: PLR0911
    cmd_info: CommandInfo,
    callback: Callable[..., Any] | None,
    *,
    framework_reason: str | None,
    ancestor_has_callback: bool,
    passthrough_reason: str | None,
) -> dict[str, Any]:
    """Decide whether `cmd_info` can be dispatched directly or must pass through."""
    if passthrough_reason:
        return _passthrough(passthrough_reason)
    if cmd_info.subcommands:
        return _passthrough("group command")
    if ancestor_has_callback:
        return _passthrough("parent group has callback or stateful options")
    if framework_reason:
        return _passthrough(framework_reason)
    if callback is None:
        return _passthrough("command has no callback")

    unwrapped = inspect.unwrap(callback)
    if inspect.iscoroutinefunction(unwrapped):
        return _passthrough("async callback")
    if not _is_importable_callable(unwrapped):
        return _passthrough("callback is not top-level importable")

    # Check params for features requiring full framework runtime
    seen_names: set[str] = set()
    for p in cmd_info.params:
        if is_help_param(p):
            continue
        if p.is_eager or not p.expose_value or p.prompt:
            return _passthrough(f"option '{p.name}' requires framework runtime")
        if p.name in seen_names:  # click's feature switches (`--upper` / `--lower`)
            return _passthrough(f"several options set parameter '{p.name}'")
        seen_names.add(p.name)
        if _is_value_flag(p) and p.flag_value is not None and _json_safe(p.flag_value) is None:
            return _passthrough(f"flag value of option '{p.name}' is not JSON-serializable")
        if p.default is not None and _json_safe(p.default) is None:  # e.g. a default factory
            return _passthrough(f"default of parameter '{p.name}' is not JSON-serializable")
        if variable := _source_variable(p.default):
            return _passthrough(f"default of parameter '{p.name}' is the value of ${variable}")

    try:
        sig = inspect.signature(unwrapped)
        annotations = inspect.get_annotations(unwrapped, eval_str=True)
    except Exception:  # noqa: BLE001
        return _passthrough("could not inspect callback signature")

    params = {p.name: p for p in cmd_info.params if not is_help_param(p)}
    coercions: dict[str, str] = {}
    for pname, sig_param in sig.parameters.items():
        if sig_param.kind in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }:
            return _passthrough(f"variadic parameter '{pname}'")
        if pname not in params:
            return _passthrough(f"extra framework parameter '{pname}'")
        ann = annotations.get(pname, sig_param.annotation)
        tag = _coercion_for_annotation(ann)
        if tag is None:
            return _passthrough(f"unsupported type on parameter '{pname}'")
        if "enum:" in tag and not _accepts_choices(ann, params[pname].choices):
            return _passthrough(f"choices of parameter '{pname}' are not the enum values")
        if tag != "raw":
            coercions[pname] = tag

    return {
        "mode": "direct",
        "module": unwrapped.__module__,
        "qualname": unwrapped.__qualname__,
        "coercions": coercions,
    }


def _accepts_choices(annotation: Any, choices: list[str] | None) -> bool:
    """Whether calling the enum class of `annotation` with the choices (strings) works."""
    while args := get_args(annotation):  # Annotated, Optional, list
        annotation = next(a for a in args if a is not type(None))
    values = [member.value for member in annotation]
    return all(c in values for c in choices or ())


def _is_value_flag(p: Param) -> bool:
    """Whether `p` is a flag that stores its `flag_value` (no counter)."""
    return p.is_flag and not p.count


def _json_number(value: Any) -> int | float | None:
    """Return a range bound as a JSON number (cyclopts also allows `Decimal` / `Fraction`).

    An infinite one is no bound.
    """
    if not isinstance(value, int) and isinstance(value, numbers.Real | Decimal):
        value = float(value)
    return value if isinstance(value, int | float) and math.isfinite(value) else None


def _param_to_manifest(p: Param, *, help_heading: str | None = None) -> dict[str, Any]:
    """Serialize a `Param` into the `clapshim` JSON representation.

    `flag_value` stays a bool (schema v1 readers expect one); `flag_value_json` holds the
    value a flag really stores, e.g. `"upper"` for click's `flag_value="upper"`.
    """
    help_text = p.help
    variable = _source_variable(p.default)
    if variable and help_text:  # argparse writes the default for `%(default)s`
        value = re.escape(os.environ[variable])
        help_text = re.sub(rf"(?<!\w){value}(?!\w)", lambda _: f"${variable}", help_text)
    return {
        "name": p.name,
        "param_type_name": p.param_type_name,
        "opts": list(p.opts),
        "secondary_opts": list(p.secondary_opts),
        "help": help_text,
        "help_heading": help_heading,
        "default": None if variable else _json_safe(p.default),
        "envvar": p.envvar,
        "type": p.type,
        "required": bool(p.required) and not variable,  # the default was enough
        "is_flag": bool(p.is_flag),
        "flag_value": bool(p.flag_value),
        "flag_value_json": _json_safe(p.flag_value) if _is_value_flag(p) else None,
        "count": bool(p.count),
        "multiple": bool(p.multiple),
        "nargs": p.nargs,
        "hidden": bool(p.hidden),
        "metavar": p.metavar,
        "choices": list(p.choices) if p.choices is not None else None,
        "case_sensitive": bool(p.case_sensitive),
        "min": _json_number(p.min_value),
        "max": _json_number(p.max_value),
        "min_open": bool(p.min_open),
        "max_open": bool(p.max_open),
        "clamp": bool(p.clamp),
        "is_eager": bool(p.is_eager),
        "expose_value": bool(p.expose_value),
        "allow_positional": bool(p.allow_positional),
    }


def _collect_source_file(obj: Any, watched: set[pathlib.Path]) -> None:
    if obj is None:
        return
    try:
        src = inspect.getsourcefile(inspect.unwrap(obj))
    except Exception:  # noqa: BLE001
        src = None
    if src:
        path = pathlib.Path(src).resolve()
        if path.is_file():
            watched.add(path)


def _is_noop_callback(fn: Callable[..., Any] | None) -> bool:
    """Return True if `fn` is `None` or an empty/docstring-only function."""
    if fn is None:
        return True
    try:
        unwrapped = inspect.unwrap(fn)
        instrs = [
            i
            for i in dis.get_instructions(unwrapped)
            if i.opname not in {"RESUME", "NOP", "NOT_TAKEN"}
        ]
    except Exception:  # noqa: BLE001
        return False
    if len(instrs) == 1 and instrs[0].opname == "RETURN_CONST" and instrs[0].argval is None:
        return True
    if len(instrs) == 2 and instrs[1].opname == "RETURN_VALUE":  # noqa: PLR2004
        return (
            instrs[0].opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT", "LOAD_NONE"}
            and instrs[0].argval is None
        )
    return False


def _command_to_manifest(
    cmd: CommandInfo,
    *,
    path: tuple[str, ...],
    extras: dict[tuple[str, ...], _CommandExtra],
    ancestor_has_callback: bool,
    passthrough_reason: str | None,
    watched: set[pathlib.Path],
) -> dict[str, Any]:
    extra = extras.get(path)
    if extra is None:  # other frameworks, or a command which isn't there until it's looked up
        extra = _CommandExtra(passthrough_reason="command is loaded lazily" if extras else None)
    callback = extra.callback if extra.callback is not None else cmd.callback
    _collect_source_file(callback, watched)

    params = [
        _param_to_manifest(p, help_heading=extra.param_headings.get(p.name))
        for p in cmd.params
        if not is_help_param(p)
    ]
    plain = _plain_text if extra.has_markup else str
    for param in params:
        param["help"] = param["help"] and plain(param["help"])
    dispatch = _analyze_direct_dispatch(
        cmd,
        callback,
        framework_reason=extra.passthrough_reason,
        ancestor_has_callback=ancestor_has_callback,
        passthrough_reason=passthrough_reason,
    )
    has_stateful_params = any(p["expose_value"] and not p["is_eager"] for p in params)
    has_own_callback = callback is not None and not _is_noop_callback(callback)
    child_ancestor_cb = ancestor_has_callback or (
        bool(cmd.subcommands) and (has_own_callback or has_stateful_params)
    )

    subcommands = {
        sub_name: _command_to_manifest(
            sub_cmd,
            path=(*path, sub_name),
            extras=extras,
            ancestor_has_callback=child_ancestor_cb,
            passthrough_reason=passthrough_reason,
            watched=watched,
        )
        for sub_name, sub_cmd in cmd.subcommands.items()
    }
    # clapshim only accepts commands of the manifest
    for sub_name, sub_cmd in cmd.subcommands.items():
        for alias in sub_cmd.aliases:
            spec = {**subcommands[sub_name], "name": alias, "hidden": True}
            subcommands.setdefault(alias, spec)
    manifest = {
        "name": cmd.name,
        "description": cmd.description and plain(cmd.description),
        "usage": cmd.usage,
        "epilog": cmd.epilog and plain(cmd.epilog),
        "deprecated": bool(cmd.deprecated),
        "hidden": bool(cmd.hidden),
        "has_callback": has_own_callback,
        **extra.context_settings,
        "dispatch": dispatch,
        "params": params,
        "subcommands": subcommands,
    }
    _add_version_option(manifest, list(extra.version_flags), hidden=False)
    return manifest


def export_manifest(
    instance: Any,
    *,
    name: str | None = None,
    version: str | None = None,
    python: str | None = None,
    entrypoint_module: str = "",
    entrypoint_attr: str = "",
    allow_direct: bool = True,
    passthrough_reason: str | None = None,
    extra_watched: list[pathlib.Path] | None = None,
) -> dict[str, Any]:
    """Export a CLI object (Typer, Click, Cleo, Cappa, Cyclopts, argparse) as a manifest dict.

    Args:
        instance: CLI application object supported by `clinspector.get_cmd_info`.
        name: Override command name (defaults to introspected name).
        version: Optional package/CLI version string.
        python: Path to Python interpreter to execute commands with (defaults to `sys.executable`).
        entrypoint_module: Importable module of the console script entrypoint.
        entrypoint_attr: Callable attribute on `entrypoint_module`.
        allow_direct: Whether eligible leaf commands may use direct lazy dispatch.
        passthrough_reason: If given, no command uses direct dispatch, for this reason.
        extra_watched: Additional source files to watch for mtime staleness checks.

    Returns:
        JSON-serializable manifest dict (schema v1).
    """
    info = get_cmd_info(instance)
    if info is None:
        msg = f"Unsupported CLI object: {type(instance)!r}"
        raise TypeError(msg)

    cmd_name = name or info.name
    if not cmd_name:
        msg = "CLI command name could not be determined; pass `name=...`."
        raise ValueError(msg)
    info.name = cmd_name

    watched: set[pathlib.Path] = set(extra_watched or [])
    if not allow_direct:
        passthrough_reason = "disabled via --no-direct"
    command_dict = _command_to_manifest(
        info,
        path=(),
        extras=_collect_command_extras(instance, info),
        ancestor_has_callback=False,
        passthrough_reason=passthrough_reason,
        watched=watched,
    )

    if hasattr(instance, "__cappa__"):  # only the call `cappa.invoke(..., version=...)` tells
        _add_version_option(command_dict, ["-v", "--version"], hidden=True)

    watched_entries = []
    for file_path in sorted(watched):
        try:
            mtime_ns = file_path.stat().st_mtime_ns
        except OSError:
            continue
        watched_entries.append({"path": str(file_path), "mtime_ns": mtime_ns})

    return {
        "schema_version": SCHEMA_VERSION,
        "name": cmd_name,
        "version": version,
        "python": python or sys.executable,
        "entrypoint": {
            "module": entrypoint_module,
            "attr": entrypoint_attr,
        },
        "watched_files": watched_entries,
        "command": command_dict,
    }


def _discover_cli_object(obj: Any, module: Any) -> Any | None:
    """Resolve the underlying CLI app object from an entrypoint callable or module."""
    if get_cmd_info(obj) is not None:
        return obj

    # 1. Inspect globals referenced by wrapper `main()` functions (e.g. `def main(): cli()`)
    code = getattr(obj, "__code__", None)
    fn_globals = getattr(obj, "__globals__", None)
    if code is not None and isinstance(fn_globals, dict):
        for ref_name in code.co_names:
            candidate = fn_globals.get(ref_name)
            if candidate is not None and get_cmd_info(candidate) is not None:
                return candidate

    # 2. Check conventional attribute names on the entrypoint module
    for attr_name in ("cli", "app", "main", "parser", "command"):
        candidate = getattr(module, attr_name, None)
        if candidate is not None and candidate is not obj and get_cmd_info(candidate) is not None:
            return candidate

    # 3. Scan all public attributes on the entrypoint module
    for attr_name, candidate in vars(module).items():
        if attr_name.startswith("_") or candidate is obj:
            continue
        if get_cmd_info(candidate) is not None:
            return candidate
    return None


def _only_calls(fn: Any, app: Any) -> bool:
    """Whether an entry point is the app itself, or a function which does nothing but call it."""
    if fn is app:
        return True
    code = getattr(fn, "__code__", None)
    if not isinstance(code, CodeType):
        return False
    body = _instructions(code)
    names = [name for name in code.co_names if fn.__globals__.get(name) is app]
    for name in names:
        for statement in _APP_CALLS:
            source = compile(f"def main(): {statement.format(name)}", "<app call>", "exec")
            template = next(c for c in source.co_consts if isinstance(c, CodeType))
            if body == _instructions(template):
                return True
    return False


def _instructions(code: CodeType) -> list[tuple[str, Any]]:
    # calls of imported modules (`sys.exit`) have an extra PUSH_NULL
    skipped = {"NOP", "PUSH_NULL"}
    return [(i.opname, i.argval) for i in dis.get_instructions(code) if i.opname not in skipped]


def _resolve_object_spec(spec: str) -> tuple[Any, str, str, list[pathlib.Path]]:
    """Load an explicit `module:attr` specification."""
    if ":" not in spec:
        msg = f"Expected `module:attr` specification, got {spec!r}"
        raise ValueError(msg)
    mod_name, attr_path = spec.split(":", 1)
    module = importlib.import_module(mod_name)
    obj: Any = module
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    watched: list[pathlib.Path] = []
    if mod_file := getattr(module, "__file__", None):
        watched.append(pathlib.Path(mod_file).resolve())
    return obj, mod_name, attr_path, watched


def _run_help_output(cmd: list[str]) -> str | None:
    """Invoke `[*cmd, '--help']` and return combined help text, or None on error."""
    try:
        proc = subprocess.run(
            [*cmd, "--help"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return None
    text = proc.stdout if proc.stdout.strip() else proc.stderr
    return text if text.strip() else None


def _help_command_to_manifest(
    cmd_info: CommandInfo,
    *,
    base_cmd: list[str],
    sub_path: list[str],
    depth: int,
    max_depth: int,
) -> dict[str, Any]:
    params = [_param_to_manifest(p) for p in cmd_info.params if not is_help_param(p)]
    subcommands: dict[str, Any] = {}
    for sub_name, sub_info in cmd_info.subcommands.items():
        if sub_name == "help":
            continue
        parsed_sub = sub_info
        if depth < max_depth:
            sub_help = _run_help_output([*base_cmd, *sub_path, sub_name])
            if sub_help:
                child = parse_help_text(sub_help)
                child.name = sub_name
                if not child.description and sub_info.description:
                    child.description = sub_info.description
                parsed_sub = child
        subcommands[sub_name] = _help_command_to_manifest(
            parsed_sub,
            base_cmd=base_cmd,
            sub_path=[*sub_path, sub_name],
            depth=depth + 1,
            max_depth=max_depth,
        )
    return {
        "name": cmd_info.name,
        "description": cmd_info.description,
        "usage": cmd_info.usage,
        "epilog": cmd_info.epilog,
        "deprecated": bool(cmd_info.deprecated),
        "hidden": bool(cmd_info.hidden),
        "has_callback": not bool(subcommands),
        "dispatch": _passthrough("parsed from --help"),
        "params": params,
        "subcommands": subcommands,
    }


def export_from_help(
    executable: str | pathlib.Path | list[str],
    *,
    name: str | None = None,
    version: str | None = None,
    python: str | None = None,
    entrypoint_module: str = "",
    entrypoint_attr: str = "",
    extra_watched: list[pathlib.Path] | None = None,
    max_depth: int = 3,
) -> dict[str, Any]:
    """Export a passthrough `clapshim` manifest by recursively parsing `--help` output.

    Useful as a fallback for opaque CLIs (e.g. `argparse` built inside `main()`, `fire`,
    or custom scripts) that do not expose a top-level framework object.
    """
    base_cmd = list(executable) if isinstance(executable, list) else [str(executable)]
    help_text = _run_help_output(base_cmd)
    if not help_text:
        msg = f"Could not capture `--help` output from {base_cmd!r}"
        raise RuntimeError(msg)

    root_info = parse_help_text(help_text)
    cmd_name = name or root_info.name or pathlib.Path(base_cmd[-1]).stem
    root_info.name = cmd_name

    watched_entries = []
    for file_path in sorted(set(extra_watched or [])):
        try:
            mtime_ns = file_path.stat().st_mtime_ns
        except OSError:
            continue
        watched_entries.append({"path": str(file_path), "mtime_ns": mtime_ns})

    command = _help_command_to_manifest(
        root_info,
        base_cmd=base_cmd,
        sub_path=[],
        depth=0,
        max_depth=max_depth,
    )
    # The parser may have missed them, or the help doesn't mention them
    _add_version_option(command, ["-V", "-v", "--version"], hidden=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "name": cmd_name,
        "version": version,
        "python": python or sys.executable,
        "entrypoint": {
            "module": entrypoint_module,
            "attr": entrypoint_attr,
        },
        "watched_files": watched_entries,
        "command": command,
    }


def export_entrypoint(
    script_name: str,
    *,
    app_spec: str | None = None,
    allow_direct: bool = True,
    from_help: bool = False,
    script_path: str | None = None,
) -> dict[str, Any]:
    """Discover an installed `console_scripts` entry point and export its `clapshim` manifest.

    Falls back to parsing `--help` output when no supported framework object is found
    and an executable script path is available.

    Args:
        script_name: Name of the installed console script (e.g. `"mknodes"`).
        app_spec: Optional explicit `module:attr` pointing to the CLI app object.
        allow_direct: Whether eligible leaf commands may use direct lazy dispatch.
        from_help: Force parsing `--help` output instead of framework introspection.
        script_path: Optional path to the original executable script, for the `--help` fallback
            and for programs without an entry point.

    Returns:
        JSON-serializable manifest dict (schema v1).
    """
    eps = list(importlib.metadata.entry_points(group="console_scripts", name=script_name))
    version: str | None = None
    ep_module = ""
    ep_attr = ""
    watched: list[pathlib.Path] = []

    if eps:
        ep = eps[0]
        if ep.dist is not None:
            version = ep.dist.version
        ep_module = ep.module
        ep_attr = ep.attr or ""

    resolved_script = script_path or shutil.which(script_name)
    if from_help:
        if not resolved_script:
            msg = f"Cannot run `--from-help`: executable for {script_name!r} not found."
            raise LookupError(msg)
        return export_from_help(
            resolved_script,
            name=script_name,
            version=version,
            python=sys.executable,
            entrypoint_module=ep_module,
            entrypoint_attr=ep_attr,
            extra_watched=watched,
        )

    ep_obj: Any = None
    if app_spec:
        if eps:
            ep_obj = eps[0].load()
        cli_obj, spec_mod, spec_attr, spec_watched = _resolve_object_spec(app_spec)
        watched.extend(spec_watched)
        # without an entry point clapshim runs the script, which may do more than call the app
        if not ep_module and not script_path and callable(cli_obj):
            ep_module, ep_attr = spec_mod, spec_attr
    else:
        if not eps:
            if resolved_script:
                return export_from_help(
                    resolved_script,
                    name=script_name,
                    version=version,
                    python=sys.executable,
                    entrypoint_module=ep_module,
                    entrypoint_attr=ep_attr,
                    extra_watched=watched,
                )
            msg = (
                f"No console_scripts entry point found for {script_name!r}; "
                "pass `--app module:attr`."
            )
            raise LookupError(msg)
        module = importlib.import_module(ep_module)
        if mod_file := getattr(module, "__file__", None):
            watched.append(pathlib.Path(mod_file).resolve())
        ep_obj = eps[0].load()
        cli_obj = _discover_cli_object(ep_obj, module)
        if cli_obj is None:
            if resolved_script:
                return export_from_help(
                    resolved_script,
                    name=script_name,
                    version=version,
                    python=sys.executable,
                    entrypoint_module=ep_module,
                    entrypoint_attr=ep_attr,
                    extra_watched=watched,
                )
            msg = (
                f"Could not discover a supported CLI app from entry point "
                f"{eps[0].value!r}; pass `--app module:attr`."
            )
            raise LookupError(msg)

    return export_manifest(
        cli_obj,
        name=script_name,
        version=version,
        python=sys.executable,
        entrypoint_module=ep_module,
        entrypoint_attr=ep_attr,
        allow_direct=allow_direct,
        passthrough_reason=None
        if ep_obj is None or _only_calls(ep_obj, cli_obj)
        else "entry point runs its own code",
        extra_watched=watched,
    )


def _cli_main(argv: list[str] | None = None) -> int:
    """Minimal stdlib CLI (`python -m clinspector.synthesis.synth_clap`) used by `clapshim`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m clinspector.synthesis.synth_clap",
        description="Export a Python CLI as a clapshim JSON manifest.",
    )
    parser.add_argument("script", help="Installed console_scripts name (e.g. mknodes)")
    parser.add_argument("--app", dest="app_spec", help="Explicit module:attr for the CLI object")
    parser.add_argument(
        "--no-direct",
        action="store_true",
        help="Disable direct lazy dispatch (always use passthrough exec)",
    )
    parser.add_argument(
        "--from-help",
        action="store_true",
        help="Parse `--help` output heuristically instead of introspecting the CLI object",
    )
    parser.add_argument(
        "--script-path",
        help="Path to the original executable script (used for the `--from-help` fallback, "
        "and to run programs that are no entry point)",
    )
    parser.add_argument("-o", "--output", help="Write JSON manifest to path (default: stdout)")
    args = parser.parse_args(argv)

    manifest = export_entrypoint(
        args.script,
        app_spec=args.app_spec,
        allow_direct=not args.no_direct,
        from_help=args.from_help,
        script_path=args.script_path,
    )
    encoded = json.dumps(manifest, indent=2, allow_nan=False) + "\n"
    if args.output:
        out_path = pathlib.Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    else:
        sys.stdout.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
