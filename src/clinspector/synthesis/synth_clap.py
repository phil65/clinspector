"""Export `CommandInfo` trees as `clapshim` JSON manifests (schema v1).

The manifest contains everything the native Rust `clapshim` binary needs to:
- Serve `--help`, `--version`, argument validation, and shell tab-completions in ~2-3 ms
  without starting Python.
- Execute valid commands either via direct lazy function dispatch (when safe) or via
  lossless pass-through `exec` of the original Python entrypoint.
"""

import dis
import enum
import importlib
import importlib.metadata
import inspect
import json
import numbers
import pathlib
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin

from clinspector.introspect import get_cmd_info
from clinspector.introspect.help_text import parse_help_text
from clinspector.synthesis import is_help_param


if TYPE_CHECKING:
    from collections.abc import Callable

    from clinspector.models.commandinfo import CommandInfo
    from clinspector.models.param import Param

SCHEMA_VERSION = 1

_JSON_PRIMITIVES = (str, int, float, bool, type(None))
_DIRECT_SIMPLE_TYPES = (str, int, float, bool)
_PASSTHROUGH_PARAM_TYPE_NAMES = {"Context", "CallbackParam", "IO", "Input", "Output"}


def _json_safe(value: Any) -> Any:
    """Convert a Python default value into a JSON-serializable representation."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, pathlib.PurePath):
        return str(value)
    if isinstance(value, enum.Enum):
        return _json_safe(value.value)
    if isinstance(value, list | tuple):
        return [_json_safe(v) for v in value]
    # Sentinel defaults such as Click's UNSET or Pydantic/Typer OptionInfo objects.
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
    if inner_origin is list or inner_origin is tuple:
        args = get_args(inner)
        if not args:
            return "raw"
        item_coercion = _coercion_for_annotation(args[0])
        if item_coercion is None:
            return None
        return "raw" if item_coercion == "raw" else f"list:{item_coercion}"
    if str(inner_origin) == "typing.Literal":
        return "raw"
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


type _CommandExtra = tuple[Callable[..., Any] | None, bool, dict[str, str]]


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


def _unwrap_typer_callbacks(instance: Any) -> dict[tuple[str, ...], _CommandExtra]:
    """Map command path tuples to `(callback, has_param_callbacks, param_headings)`."""
    result: dict[tuple[str, ...], _CommandExtra] = {}
    # Handle Typer instances via `typer.main.get_command` + registered commands
    typer_cmds = getattr(instance, "registered_commands", None)
    typer_groups = getattr(instance, "registered_groups", None)
    if typer_cmds is not None and typer_groups is not None:
        _collect_typer_callbacks(instance, (), result)
        return result
    # Handle Click Command / Group directly
    if hasattr(instance, "params") and hasattr(instance, "get_params"):
        _collect_click_callbacks(instance, (), result)
    return result


def _collect_typer_callbacks(
    app: Any,
    prefix: tuple[str, ...],
    out: dict[tuple[str, ...], _CommandExtra],
) -> None:
    try:
        from typer.main import get_command

        click_cmd = get_command(app)
    except Exception:  # noqa: BLE001
        click_cmd = None

    root_cb = getattr(getattr(app, "registered_callback", None), "callback", None)
    root_has_param_cb = _click_cmd_has_param_callbacks(click_cmd)
    out[prefix] = (root_cb, root_has_param_cb, _extract_param_headings(click_cmd))

    click_subcommands = getattr(click_cmd, "commands", {}) if click_cmd is not None else {}
    for cmd_info in getattr(app, "registered_commands", []):
        cb = cmd_info.callback
        name = cmd_info.name or (cb.__name__.replace("_", "-") if cb else "")
        if not name:
            continue
        sub_click = click_subcommands.get(name)
        out[(*prefix, name)] = (
            cb,
            _click_cmd_has_param_callbacks(sub_click),
            _extract_param_headings(sub_click),
        )

    for grp_info in getattr(app, "registered_groups", []):
        if grp_info.typer_instance is None:
            continue
        grp_name = grp_info.name or getattr(grp_info.typer_instance.info, "name", None) or ""
        if grp_name:
            _collect_typer_callbacks(grp_info.typer_instance, (*prefix, grp_name), out)


def _collect_click_callbacks(
    cmd: Any,
    prefix: tuple[str, ...],
    out: dict[tuple[str, ...], _CommandExtra],
) -> None:
    out[prefix] = (
        getattr(cmd, "callback", None),
        _click_cmd_has_param_callbacks(cmd),
        _extract_param_headings(cmd),
    )
    for name, sub in getattr(cmd, "commands", {}).items():
        _collect_click_callbacks(sub, (*prefix, name), out)


def _click_cmd_has_param_callbacks(cmd: Any) -> bool:
    if cmd is None:
        return False
    return any(getattr(p, "callback", None) is not None for p in getattr(cmd, "params", []))


def _passthrough(reason: str) -> dict[str, Any]:
    return {"mode": "passthrough", "reason": reason}


def _analyze_direct_dispatch(  # noqa: PLR0911
    cmd_info: CommandInfo,
    callback: Callable[..., Any] | None,
    *,
    has_param_callbacks: bool,
    ancestor_has_callback: bool,
    allow_direct: bool,
) -> dict[str, Any]:
    """Decide whether `cmd_info` can be dispatched directly or must pass through."""
    if not allow_direct:
        return _passthrough("disabled via --no-direct")
    if cmd_info.subcommands:
        return _passthrough("group command")
    if ancestor_has_callback:
        return _passthrough("parent group has callback or stateful options")
    if has_param_callbacks:
        return _passthrough("option has parameter callback")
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

    try:
        sig = inspect.signature(unwrapped)
        annotations = inspect.get_annotations(unwrapped, eval_str=True)
    except Exception:  # noqa: BLE001
        return _passthrough("could not inspect callback signature")

    param_names = {p.name for p in cmd_info.params if not is_help_param(p)}
    coercions: dict[str, str] = {}
    for pname, sig_param in sig.parameters.items():
        if sig_param.kind in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }:
            return _passthrough(f"variadic parameter '{pname}'")
        if pname not in param_names:
            return _passthrough(f"extra framework parameter '{pname}'")
        ann = annotations.get(pname, sig_param.annotation)
        tag = _coercion_for_annotation(ann)
        if tag is None:
            return _passthrough(f"unsupported type on parameter '{pname}'")
        if tag != "raw":
            coercions[pname] = tag

    return {
        "mode": "direct",
        "module": unwrapped.__module__,
        "qualname": unwrapped.__qualname__,
        "coercions": coercions,
    }


def _is_value_flag(p: Param) -> bool:
    """Whether `p` is a flag that stores its `flag_value` (no counter)."""
    return p.is_flag and not p.count


def _json_number(value: Any) -> int | float | None:
    """Return a range bound as a JSON number (cyclopts also allows `Decimal` / `Fraction`)."""
    if value is None or isinstance(value, int | float):
        return value
    return float(value) if isinstance(value, numbers.Real) else None


def _param_to_manifest(p: Param, *, help_heading: str | None = None) -> dict[str, Any]:
    """Serialize a `Param` into the `clapshim` JSON representation.

    `flag_value` stays a bool (schema v1 readers expect one); `flag_value_json` holds the
    value a flag really stores, e.g. `"upper"` for click's `flag_value="upper"`.
    """
    return {
        "name": p.name,
        "param_type_name": p.param_type_name,
        "opts": list(p.opts),
        "secondary_opts": list(p.secondary_opts),
        "help": p.help,
        "help_heading": help_heading,
        "default": _json_safe(p.default),
        "envvar": p.envvar,
        "type": p.type,
        "required": bool(p.required),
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
    extra_callbacks: dict[tuple[str, ...], _CommandExtra],
    ancestor_has_callback: bool,
    allow_direct: bool,
    watched: set[pathlib.Path],
) -> dict[str, Any]:
    cb_override, has_param_cb, param_headings = extra_callbacks.get(path, (None, False, {}))
    callback = cb_override if cb_override is not None else cmd.callback
    _collect_source_file(callback, watched)

    params = [
        _param_to_manifest(p, help_heading=param_headings.get(p.name))
        for p in cmd.params
        if not is_help_param(p)
    ]
    dispatch = _analyze_direct_dispatch(
        cmd,
        callback,
        has_param_callbacks=has_param_cb,
        ancestor_has_callback=ancestor_has_callback,
        allow_direct=allow_direct,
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
            extra_callbacks=extra_callbacks,
            ancestor_has_callback=child_ancestor_cb,
            allow_direct=allow_direct,
            watched=watched,
        )
        for sub_name, sub_cmd in cmd.subcommands.items()
    }
    # clapshim only accepts commands of the manifest
    for sub_name, sub_cmd in cmd.subcommands.items():
        for alias in sub_cmd.aliases:
            spec = {**subcommands[sub_name], "name": alias, "hidden": True}
            subcommands.setdefault(alias, spec)
    return {
        "name": cmd.name,
        "description": cmd.description,
        "usage": cmd.usage,
        "epilog": cmd.epilog,
        "deprecated": bool(cmd.deprecated),
        "hidden": bool(cmd.hidden),
        "has_callback": has_own_callback,
        "dispatch": dispatch,
        "params": params,
        "subcommands": subcommands,
    }


def export_manifest(
    instance: Any,
    *,
    name: str | None = None,
    version: str | None = None,
    python: str | None = None,
    entrypoint_module: str = "",
    entrypoint_attr: str = "",
    allow_direct: bool = True,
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
    extra_callbacks = _unwrap_typer_callbacks(instance)
    command_dict = _command_to_manifest(
        info,
        path=(),
        extra_callbacks=extra_callbacks,
        ancestor_has_callback=False,
        allow_direct=allow_direct,
        watched=watched,
    )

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
        "command": _help_command_to_manifest(
            root_info,
            base_cmd=base_cmd,
            sub_path=[],
            depth=0,
            max_depth=max_depth,
        ),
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
        script_path: Optional path to the original executable script for `--help` fallback.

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
        if ":" in ep.value:
            ep_module, ep_attr = ep.value.split(":", 1)
        else:
            ep_module = ep.value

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

    if app_spec:
        cli_obj, spec_mod, spec_attr, spec_watched = _resolve_object_spec(app_spec)
        watched.extend(spec_watched)
        if not ep_module:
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
        help="Path to the original executable script (used for `--from-help` fallback)",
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
    encoded = json.dumps(manifest, indent=2) + "\n"
    if args.output:
        out_path = pathlib.Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(encoded, encoding="utf-8")
    else:
        sys.stdout.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
