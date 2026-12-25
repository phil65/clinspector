import argparse
import dataclasses
import decimal
import enum
import fractions
import importlib
import importlib.metadata
import json
import pathlib
import sys
import types
import typing

import pytest

from clinspector.synthesis.synth_clap import SCHEMA_VERSION, export_from_help, export_manifest


if typing.TYPE_CHECKING:
    from collections.abc import Callable


class _Color(enum.StrEnum):
    RED = "red"
    BLUE = "blue"


def _simple_leaf(target: pathlib.Path, color: _Color = _Color.RED, verbose: bool = False) -> None:
    """Simple leaf command eligible for direct dispatch."""


def _click_group_callback(debug: bool = False) -> None:
    """Group callback."""


def _click_subcommand(name: str, count: int = 1) -> None:
    """Subcommand under a group."""


def test_export_manifest_click_direct_and_passthrough():
    click = pytest.importorskip("click")

    @click.group()
    def root() -> None:
        """Root group."""

    root.add_command(
        click.Command(
            name="simple",
            callback=_simple_leaf,
            params=[
                click.Argument(["target"], type=click.Path(path_type=pathlib.Path)),
                click.Option(["--color"], type=click.Choice(["red", "blue"]), default="red"),
                click.Option(["-v", "--verbose"], is_flag=True, default=False),
            ],
            help="Simple command.",
        )
    )

    @root.command()
    @click.pass_context
    def with_ctx(ctx: click.Context) -> None:
        """Needs click context."""
        _ = ctx

    manifest = export_manifest(
        root,
        name="demo",
        version="1.2.3",
        entrypoint_module="demo.cli",
        entrypoint_attr="root",
    )
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["name"] == "demo"
    assert manifest["version"] == "1.2.3"
    assert manifest["entrypoint"] == {"module": "demo.cli", "attr": "root"}

    simple = manifest["command"]["subcommands"]["simple"]
    assert simple["dispatch"]["mode"] == "direct"
    assert simple["dispatch"]["module"] == _simple_leaf.__module__
    assert simple["dispatch"]["qualname"] == "_simple_leaf"
    assert simple["dispatch"]["coercions"]["target"] == "path"
    assert simple["dispatch"]["coercions"]["color"].startswith("enum:")

    # Help param is omitted so clap manages --help itself
    param_names = [p["name"] for p in simple["params"]]
    assert "help" not in param_names
    assert param_names == ["target", "color", "verbose"]

    # Command with click.Context falls back to passthrough with an actionable reason
    with_ctx_cmd = manifest["command"]["subcommands"]["with-ctx"]
    assert with_ctx_cmd["dispatch"]["mode"] == "passthrough"
    assert "reason" in with_ctx_cmd["dispatch"]

    # allow_direct=False forces passthrough everywhere
    passthrough_manifest = export_manifest(root, name="demo", allow_direct=False)
    assert passthrough_manifest["command"]["subcommands"]["simple"]["dispatch"] == {
        "mode": "passthrough",
        "reason": "disabled via --no-direct",
    }


def test_export_manifest_typer_param_callback_and_help_heading():
    typer = pytest.importorskip("typer")

    app = typer.Typer(name="mytyper", help="Demo Typer app.")
    app.command(name="direct")(_simple_leaf)

    def _opt_cb(value: bool) -> bool:
        return value

    @app.command(name="with-cb")
    def with_cb(
        flag: bool = typer.Option(False, "--flag", callback=_opt_cb, rich_help_panel="Advanced"),
    ) -> None:
        _ = flag

    manifest = export_manifest(app, name="mytyper")
    assert manifest["command"]["subcommands"]["direct"]["dispatch"]["mode"] == "direct"
    with_cb_cmd = manifest["command"]["subcommands"]["with-cb"]
    assert with_cb_cmd["dispatch"] == {
        "mode": "passthrough",
        "reason": "option has parameter callback",
    }
    flag_param = next(p for p in with_cb_cmd["params"] if p["name"] == "flag")
    assert flag_param["help_heading"] == "Advanced"


def test_export_manifest_group_with_callback_forces_passthrough_for_children():
    click = pytest.importorskip("click")

    grp = click.Group(
        name="grp",
        callback=_click_group_callback,
        params=[click.Option(["--debug"], is_flag=True, default=False)],
    )
    grp.add_command(
        click.Command(
            name="run",
            callback=_click_subcommand,
            params=[
                click.Argument(["name"]),
                click.Option(["--count"], type=int, default=1),
            ],
        )
    )
    manifest = export_manifest(grp, name="grp")
    assert manifest["command"]["subcommands"]["run"]["dispatch"] == {
        "mode": "passthrough",
        "reason": "parent group has callback or stateful options",
    }


def test_export_from_help_parses_opaque_argparse_script(tmp_path: pathlib.Path):
    script = tmp_path / "opaque_tool.py"
    script.write_text(
        "import argparse\n"
        "p = argparse.ArgumentParser(prog='opaque', description='Opaque CLI tool.')\n"
        "sub = p.add_subparsers(dest='cmd')\n"
        "b = sub.add_parser('build', help='Build project')\n"
        "b.add_argument('--release', action='store_true', help='Release build')\n"
        "p.parse_args()\n",
        encoding="utf-8",
    )

    manifest = export_from_help([sys.executable, str(script)], name="opaque", version="0.2.0")
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["name"] == "opaque"
    assert manifest["version"] == "0.2.0"
    assert "build" in manifest["command"]["subcommands"]
    build_cmd = manifest["command"]["subcommands"]["build"]
    assert build_cmd["dispatch"] == {"mode": "passthrough", "reason": "parsed from --help"}
    assert any("--release" in p["opts"] for p in build_cmd["params"])


_APP_MODULE = """
import click


@click.command()
@click.option("--name", default="x")
def cli(name):
    '''Say hello.'''


def main():
    cli()
"""


@pytest.fixture
def app_module(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    pytest.importorskip("click")
    path = tmp_path / "clap_test_app.py"
    path.write_text(_APP_MODULE, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "clap_test_app", raising=False)
    return path


def test_export_entrypoint_with_app_spec(app_module: pathlib.Path):
    from clinspector.synthesis.synth_clap import export_entrypoint

    manifest = export_entrypoint("clap-test-no-such-script", app_spec="clap_test_app:cli")
    assert manifest["name"] == "clap-test-no-such-script"
    assert manifest["entrypoint"] == {"module": "clap_test_app", "attr": "cli"}
    assert [w["path"] for w in manifest["watched_files"]] == [str(app_module.resolve())]
    assert manifest["command"]["description"] == "Say hello."
    assert [p["name"] for p in manifest["command"]["params"]] == ["name"]


def test_export_entrypoint_of_a_script_without_entry_point(
    app_module: pathlib.Path, tmp_path: pathlib.Path
):
    """Clapshim runs the script then: only the script calls `parse_args()` of a parser."""
    from clinspector.synthesis.synth_clap import _cli_main, export_entrypoint

    with app_module.open("a", encoding="utf-8") as file:
        file.write("\nimport argparse\nparser = argparse.ArgumentParser('demo')\n")
    out = tmp_path / "manifest.json"
    args = ["clap-demo", "--script-path", str(tmp_path / "clap-demo"), "-o", str(out), "--app"]
    for attr in ("parser", "cli"):
        assert _cli_main([*args, f"clap_test_app:{attr}"]) == 0
        manifest = json.loads(out.read_text(encoding="utf-8"))
        assert manifest["entrypoint"] == {"module": "", "attr": ""}
    # a parser can't be called, with or without a script
    manifest = export_entrypoint("clap-test-no-such-script", app_spec="clap_test_app:parser")
    assert manifest["entrypoint"] == {"module": "", "attr": ""}


def test_export_entrypoint_with_extras_strips_extras_from_attr(
    load_app: ModuleFactory, monkeypatch: pytest.MonkeyPatch
):
    from clinspector.synthesis.synth_clap import export_entrypoint

    pytest.importorskip("click")
    load_app(_ENTRYPOINT_MODULE)
    entry_point = importlib.metadata.EntryPoint(
        "clap-demo", "clap_loaded_app:app [cli]", "console_scripts"
    )
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **_: [entry_point])
    manifest = export_entrypoint("clap-demo")
    assert manifest["entrypoint"] == {"module": "clap_loaded_app", "attr": "app"}


def test_export_entrypoint_errors():
    from clinspector.synthesis.synth_clap import export_entrypoint

    with pytest.raises(LookupError, match="No console_scripts entry point"):
        export_entrypoint("clap-test-no-such-script")
    with pytest.raises(LookupError, match="--from-help"):
        export_entrypoint("clap-test-no-such-script", from_help=True)
    with pytest.raises(ValueError, match="module:attr"):
        export_entrypoint("clap-test-no-such-script", app_spec="no_colon")


def test_discover_cli_object(app_module: pathlib.Path):
    from clinspector.synthesis.synth_clap import _discover_cli_object

    module = importlib.import_module("clap_test_app")
    # `main()` wraps the click command: found via the names its code references
    assert _discover_cli_object(module.main, module) is module.cli
    assert _discover_cli_object(module.cli, module) is module.cli
    assert _discover_cli_object(object(), sys) is None


def test_cli_main_writes_manifest(app_module: pathlib.Path, tmp_path: pathlib.Path):
    from clinspector.synthesis.synth_clap import _cli_main

    out = tmp_path / "out" / "manifest.json"
    args = ["clap-test-no-such-script", "--app", "clap_test_app:cli", "--no-direct", "-o", str(out)]
    assert _cli_main(args) == 0
    manifest = json.loads(out.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["command"]["dispatch"] == {
        "mode": "passthrough",
        "reason": "disabled via --no-direct",
    }


def test_json_safe_defaults():
    from clinspector.synthesis.synth_clap import _json_safe

    assert _json_safe(pathlib.PurePosixPath("a/b")) == "a/b"
    assert _json_safe(_Color.BLUE) == "blue"
    assert _json_safe(("a", pathlib.PurePosixPath("b"), 1)) == ["a", "b", 1]
    assert _json_safe(object()) is None


Context = type("Context", (), {})  # named like click's / typer's Context


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (str, "raw"),
        (int | None, "raw"),
        (list[int], "raw"),
        (list, None),  # bare containers: passthrough
        (typing.Literal["a", "b"], "raw"),
        (typing.Literal[1, 2], None),
        (tuple[int, int], None),
        (typing.Annotated[int, "meta"], "raw"),
        (pathlib.Path, "path"),
        (pathlib.Path | None, "path"),
        (list[pathlib.Path], "list:path"),
        (_Color, f"enum:{__name__}:_Color"),
        (list[Context], None),
        (Context, None),
        (dict[str, int], None),
    ],
)
def test_coercion_for_annotation(annotation: object, expected: str | None):
    from clinspector.synthesis.synth_clap import _coercion_for_annotation

    assert _coercion_for_annotation(annotation) == expected


def _transform(text: str, transform: str = "lower") -> None:
    """Two flags that set one parameter."""


def _constrained(n: int = 1, fmt: str = "json", shout: str = "", level: int = 0) -> None:
    """Range, case-insensitive choice and non-bool flag values."""


def test_export_manifest_ranges_case_and_flag_values():
    click = pytest.importorskip("click")

    cmd = click.Command(
        name="constrained",
        callback=_constrained,
        params=[
            click.Option(["--n"], type=click.IntRange(0, 10, max_open=True), default=1),
            click.Option(["--fmt"], type=click.Choice(["json", "yaml"], case_sensitive=False)),
            click.Option(["--shout"], flag_value="!!", default=""),
            click.Option(["--level"], flag_value=3, type=int, default=0),
            click.Option(["--clamped"], type=click.FloatRange(0, 1, clamp=True)),
        ],
    )
    manifest = export_manifest(cmd, name="constrained")
    params = {p["name"]: p for p in manifest["command"]["params"]}
    n = params["n"]
    assert (n["min"], n["max"], n["min_open"], n["max_open"]) == (0, 10, False, True)
    assert n["clamp"] is False
    assert params["clamped"]["clamp"] is True
    assert params["fmt"]["case_sensitive"] is False
    assert params["n"]["case_sensitive"] is True
    # `flag_value` stays a bool for older clapshim versions; the real value is next to it
    assert (params["shout"]["flag_value"], params["shout"]["flag_value_json"]) == (True, "!!")
    assert params["level"]["flag_value_json"] == 3  # noqa: PLR2004
    assert params["n"]["flag_value_json"] is None


def test_options_sharing_a_parameter_name_pass_through():
    click = pytest.importorskip("click")

    cmd = click.Command(
        name="transform",
        callback=_transform,
        params=[
            click.Argument(["text"]),
            click.Option(["--upper", "transform"], flag_value="upper"),
            click.Option(["--lower", "transform"], flag_value="lower", default=True),
        ],
    )
    dispatch = export_manifest(cmd, name="transform")["command"]["dispatch"]
    assert dispatch == {
        "mode": "passthrough",
        "reason": "several options set parameter 'transform'",
    }


def test_flag_value_that_is_no_json_passes_through():
    click = pytest.importorskip("click")

    cmd = click.Command(
        name="constrained",
        callback=_constrained,
        params=[click.Option(["--shout"], flag_value=object(), default="")],
    )
    manifest = export_manifest(cmd, name="constrained")
    assert manifest["command"]["dispatch"]["mode"] == "passthrough"
    assert "shout" in manifest["command"]["dispatch"]["reason"]


type ModuleFactory = Callable[[str], types.ModuleType]


@pytest.fixture
def load_app(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> ModuleFactory:
    """Import a module with an app, so that its functions are top-level importable."""

    def load(source: str) -> types.ModuleType:
        (tmp_path / "clap_loaded_app.py").write_text(source, encoding="utf-8")
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.delitem(sys.modules, "clap_loaded_app", raising=False)
        return importlib.import_module("clap_loaded_app")

    return load


def _dispatches(app: object) -> dict[str, str]:
    """Return the reason to pass through, or `direct`, for each subcommand."""
    subcommands = export_manifest(app, name="tool")["command"]["subcommands"]
    dispatches = {name: cmd["dispatch"] for name, cmd in subcommands.items()}
    return {name: d.get("reason", d["mode"]) for name, d in dispatches.items()}


_CONVERTED = "value of parameter 'value' is converted or validated by the framework"
_DYNAMIC_DEFAULT = "default of parameter 'value' is not JSON-serializable"
_OTHER_CHOICES = "choices of parameter 'value' are not the enum values"

_CLICK_MODULE = """
import enum
import pathlib

import click


class Color(enum.Enum):
    RED = "r"


class Hex(click.ParamType):
    name = "hex"

    def convert(self, value, param, ctx):
        return int(value, 16)


def show(value): ...


def show_path(value: pathlib.Path): ...


TYPES = {
    "string": click.STRING,
    "integer": click.INT,
    "choice": click.Choice(["a", "b"]),
    "path": click.Path(),
    "existing-path": click.Path(exists=True),
    "converted-path": click.Path(path_type=pathlib.Path),
    "custom": Hex(),
    "file": click.File(),
    "enum": click.Choice(Color),
}
app = click.Group(commands=[
    click.Command(name, callback=show, params=[click.Option(["--value"], type=type_)])
    for name, type_ in TYPES.items()
])
path = click.Option(["--value"], type=click.Path(path_type=pathlib.Path))
app.add_command(click.Command("annotated-path", callback=show_path, params=[path]))
dynamic = click.Option(["--value"], default=lambda: "x")
app.add_command(click.Command("dynamic-default", callback=show, params=[dynamic]))
"""


def test_click_types_that_convert_or_validate_pass_through(load_app: ModuleFactory):
    pytest.importorskip("click")
    assert _dispatches(load_app(_CLICK_MODULE).app) == {
        "string": "direct",
        "integer": "direct",
        "choice": "direct",
        "path": "direct",
        "existing-path": _CONVERTED,
        "converted-path": _CONVERTED,
        "custom": _CONVERTED,
        "file": _CONVERTED,
        "enum": _CONVERTED,
        "annotated-path": "direct",
        "dynamic-default": _DYNAMIC_DEFAULT,
    }


_TYPER_MODULE = """
import enum
from pathlib import Path
from typing import Annotated

import typer


class Color(enum.Enum):
    RED = "r"


class Mixed(enum.Enum):
    NAME = "name"
    NUMBER = 2


app = typer.Typer()


@app.command()
def plain(value: Path, color: Color = Color.RED, n: Annotated[int, typer.Option(min=1)] = 1): ...


@app.command()
def existing(value: Annotated[Path, typer.Argument(exists=True)]): ...


@app.command()
def resolved(value: Annotated[Path, typer.Argument(resolve_path=True)]): ...


@app.command()
def parsed(value: Annotated[str, typer.Option(parser=str.upper)] = "a"): ...


@app.command()
def factory(value: Annotated[str, typer.Option(default_factory=lambda: "made")]): ...


@app.command()
def mixed(value: Mixed = Mixed.NAME): ...
"""


def test_typer_parameters_that_convert_or_validate_pass_through(load_app: ModuleFactory):
    pytest.importorskip("typer")
    assert _dispatches(load_app(_TYPER_MODULE).app) == {
        "plain": "direct",
        "existing": _CONVERTED,
        "resolved": _CONVERTED,
        "parsed": _CONVERTED,
        "factory": _DYNAMIC_DEFAULT,
        "mixed": _OTHER_CHOICES,
    }


_CYCLOPTS_MODULE = """
import enum
from typing import Annotated

from cyclopts import App, Group, Parameter
from cyclopts.validators import MutuallyExclusive, Number


class Color(enum.Enum):
    RED = "r"


def check(*args, **kwargs): ...


app = App(name="tool")
configured = App(name="tool", config=check)
exclusive = Group("Exclusive", validator=MutuallyExclusive())


@configured.command
@app.command
def plain(value: Annotated[int, Parameter(validator=Number(gte=1))] = 1): ...


@app.command
def even(value: Annotated[int, Parameter(validator=Number(modulo=2))] = 2): ...


@app.command
def validated(value: Annotated[int, Parameter(validator=check)] = 1): ...


@app.command
def converted(value: Annotated[int, Parameter(converter=check)] = 1): ...


@app.command
def grouped(value: Annotated[int, Parameter(group=exclusive)] = 1): ...


@app.command(validator=check)
def command(value: int = 1): ...


@app.command
def color(value: Color = Color.RED): ...
"""


def test_cyclopts_parameters_that_convert_or_validate_pass_through(load_app: ModuleFactory):
    pytest.importorskip("cyclopts")
    module = load_app(_CYCLOPTS_MODULE)
    assert _dispatches(module.app) == {
        "plain": "direct",
        "even": _CONVERTED,
        "validated": _CONVERTED,
        "converted": _CONVERTED,
        "grouped": "parameters are validated by the framework",
        "command": "parameters are validated by the framework",
        "color": _OTHER_CHOICES,
    }
    assert _dispatches(module.configured) == {"plain": "values can come from the config of the app"}


_TYPER_CALLBACK_MODULE = """
from typing import Annotated

import typer


def upper(value: str) -> str:
    return value.upper()


Upper = Annotated[str, typer.Option(callback=upper)]
app = typer.Typer()
nameless = typer.Typer()


@app.command()
def Shout(value: Upper = "a"): ...


@nameless.command()
def nested(value: Upper = "a"): ...


@nameless.command()
def Snake_Case(value: str = "a"): ...


app.add_typer(nameless)
"""


def test_typer_option_callbacks_are_found_under_the_final_command_name(load_app: ModuleFactory):
    pytest.importorskip("typer")
    assert _dispatches(load_app(_TYPER_CALLBACK_MODULE).app) == {
        "shout": "option has parameter callback",
        "nested": "option has parameter callback",
        "snake-case": "direct",
    }


def test_export_manifest_click_context_settings():
    click = pytest.importorskip("click")
    settings = {"ignore_unknown_options": True}
    group = click.Group(
        commands=[
            click.Command("run", context_settings=settings),
            click.Command("extra", context_settings={"allow_extra_args": True}),
            click.Command("plain"),
        ]
    )
    command = export_manifest(group, name="tool")["command"]
    keys = ("ignore_unknown_options", "allow_extra_args")
    assert {n: [c[k] for k in keys] for n, c in command["subcommands"].items()} == {
        "run": [True, False],
        "extra": [False, True],
        "plain": [False, False],
    }
    assert [command[k] for k in keys] == [False, False]


_ENTRYPOINT_MODULE = """
import sys

import click

STATE = {}


def show(): ...


app = click.Command("show", callback=show)


def calls_app():
    'Run the app.'
    app()


def returns_app():
    return app()


def exits_with_app():
    sys.exit(app())


def raises_app() -> None:
    raise SystemExit(app())


def sets_up():
    STATE["configured"] = True
    app()


def passes_arguments():
    app(obj=STATE)


def handles_errors():
    try:
        app()
    except ValueError:
        sys.exit(7)
"""


@pytest.mark.parametrize("app_spec", [None, "clap_loaded_app:app"])
@pytest.mark.parametrize(
    ("attr", "direct"),
    [
        ("app", True),
        ("calls_app", True),
        ("returns_app", True),
        ("exits_with_app", True),
        ("raises_app", True),
        ("sets_up", False),
        ("passes_arguments", False),
        ("handles_errors", False),
    ],
)
def test_entrypoint_with_own_code_passes_through(
    load_app: ModuleFactory,
    monkeypatch: pytest.MonkeyPatch,
    attr: str,
    direct: bool,
    app_spec: str | None,
):
    from clinspector.synthesis.synth_clap import export_entrypoint

    pytest.importorskip("click")
    load_app(_ENTRYPOINT_MODULE)
    entry_point = importlib.metadata.EntryPoint(
        "clap-demo", f"clap_loaded_app:{attr}", "console_scripts"
    )
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **_: [entry_point])
    dispatch = export_entrypoint("clap-demo", app_spec=app_spec)["command"]["dispatch"]
    if direct:
        assert dispatch["mode"] == "direct"
    else:
        assert dispatch == {"mode": "passthrough", "reason": "entry point runs its own code"}


@pytest.mark.parametrize("mode", ["rich", None])
def test_typer_markup_is_removed_from_help_texts(mode: typing.Literal["rich"] | None):
    """The shim prints the texts as they are, Typer renders them."""
    typer = pytest.importorskip("typer")
    pytest.importorskip("rich")
    app = typer.Typer(rich_markup_mode=mode, add_completion=False)
    texts = {
        "Create an [bold]item[/bold] :rocket:": "Create an item 🚀",
        "See [link=https://example.org]the docs[/link]": "See the docs",
        "Its [green]kind[/green]": "Its kind",
        "Its name [1] and [/broken]": "Its name [1] and [/broken]",
    }
    description, epilog, kind_help, name_help = texts

    @app.command(help=description, epilog=epilog)
    def create(
        kind: str = typer.Option("x", help=kind_help),
        name: str = typer.Option("x", help=name_help),
    ) -> None: ...

    command = export_manifest(app, name="tool")["command"]
    exported = [command["description"], command["epilog"], *(p["help"] for p in command["params"])]
    assert exported == list(texts.values() if mode else texts)


_PYDANTIC_MODULE = """
from typing import Annotated
from pydantic import AfterValidator, Field, PositiveInt
import typer

app = typer.Typer()

@app.command()
def plain(value: Annotated[str, "Some text", typer.Option()] = "a", n: int = 1): ...

@app.command()
def validator(value: Annotated[str, AfterValidator(str.upper)] = "a"): ...

@app.command()
def constraint(value: Annotated[int, typer.Option(), Field(gt=0)] = 1): ...

@app.command()
def optional(value: PositiveInt | None = None): ...

@app.command()
def items(value: list[Annotated[str, AfterValidator(str.upper)]] = []): ...
"""


def test_typer_parameters_validated_by_pydantic_pass_through(load_app: ModuleFactory):
    typer = pytest.importorskip("typer")
    pytest.importorskip("pydantic")
    pytest.importorskip("typer._coercion", reason=f"typer {typer.__version__} has no validators")
    assert _dispatches(load_app(_PYDANTIC_MODULE).app) == {
        "plain": "direct",
        "validator": _CONVERTED,
        "constraint": _CONVERTED,
        "optional": _CONVERTED,
        "items": _CONVERTED,
    }


_INFINITE_MODULE = """
import math
import click

def show(value): ...

app = click.Group(commands=[
    click.Command(name, callback=show, params=[click.Option(["--value"], **settings)])
    for name, settings in {
        "bound": {"type": click.FloatRange(0.0, math.inf), "default": 1.0},
        "default": {"type": float, "default": math.inf},
        "items": {"type": float, "multiple": True, "default": [1.0, math.nan]},
    }.items()
])
"""


def test_infinite_numbers_are_not_in_the_manifest(load_app: ModuleFactory):
    """`Infinity` and `NaN` aren't JSON, clapshim can't read them."""
    pytest.importorskip("click")
    app = load_app(_INFINITE_MODULE).app
    assert _dispatches(app) == {
        "bound": "direct",
        "default": _DYNAMIC_DEFAULT,
        "items": _DYNAMIC_DEFAULT,
    }
    manifest = export_manifest(app, name="tool")
    json.dumps(manifest, allow_nan=False)
    bound = manifest["command"]["subcommands"]["bound"]["params"][0]
    assert (bound["min"], bound["max"]) == (0.0, None)


def test_range_bounds_of_other_number_types():
    from clinspector.synthesis.synth_clap import _json_number

    assert _json_number(decimal.Decimal("0.5")) == 0.5  # noqa: PLR2004
    assert _json_number(fractions.Fraction(1, 2)) == 0.5  # noqa: PLR2004
    assert _json_number(decimal.Decimal("-Infinity")) is None


def _version_options(command: dict[str, typing.Any]) -> list[tuple[list[str], bool]]:
    return [(p["opts"], p["hidden"]) for p in command["params"] if p["is_eager"] and p["is_flag"]]


def test_version_option_of_cyclopts():
    """Without the option in the manifest, clapshim prints the version of the distribution."""
    cyclopts = pytest.importorskip("cyclopts")
    app = cyclopts.App(name="tool", version="9.9", version_flags=["--version", "-V"])
    app.command(lambda: None, name="hi")
    command = export_manifest(app)["command"]
    assert _version_options(command) == [(["--version", "-V"], False)]
    assert _version_options(command["subcommands"]["hi"]) == [(["--version", "-V"], False)]
    app = cyclopts.App(name="tool", version_flags=[])
    assert _version_options(export_manifest(app)["command"]) == []


def test_version_option_of_cappa():
    cappa = pytest.importorskip("cappa")

    @cappa.command
    @dataclasses.dataclass
    class Main:
        verbose: typing.Annotated[bool, cappa.Arg(short="-v")] = False

    command = export_manifest(Main, name="main")["command"]
    assert _version_options(command) == [(["--version"], True)]


def test_version_option_of_programs_read_from_help(tmp_path: pathlib.Path):
    script = tmp_path / "tool.py"
    parser = "argparse.ArgumentParser()"
    script.write_text(f"import argparse\np = {parser}\np.add_argument('-v')\np.parse_args()\n")
    command = export_from_help([sys.executable, str(script)], name="tool")["command"]
    assert _version_options(command) == [(["-V", "--version"], True)]


def _login(token: str = "", tags: list[str] | None = None, root: str = ".") -> None:
    """Command whose defaults come from the environment."""


def test_defaults_from_the_environment_are_not_in_the_manifest(monkeypatch: pytest.MonkeyPatch):
    # Regression: the manifest had the value from the time of the export, and clapshim used it.
    click = pytest.importorskip("click")
    monkeypatch.setenv("DEMO_TOKEN", "from-env")
    monkeypatch.setenv("DEMO_ROOT", str(pathlib.Path.cwd()))

    def export(*params: typing.Any) -> dict[str, typing.Any]:
        command = click.Command("login", params=list(params), callback=_login)
        return export_manifest(command, name="login")["command"]

    token = click.Option(["--token"], default="from-env", required=True)
    tags = click.Option(["--tags"], default=["a", "from-env"], multiple=True)
    root = click.Option(["--root"], default=str(pathlib.Path.cwd()))
    command = export(token, tags, root)
    assert "from-env" not in json.dumps(command)
    assert [p["default"] for p in command["params"]] == [None, None, str(pathlib.Path.cwd())]
    assert not command["params"][0]["required"]
    assert command["dispatch"] == {
        "mode": "passthrough",
        "reason": "default of parameter 'token' is the value of $DEMO_TOKEN",
    }

    # Other defaults stay
    token = click.Option(["--token"], default="from-env-2")
    command = export(token, click.Option(["--tags"], multiple=True), root)
    assert command["params"][0]["default"] == "from-env-2"
    assert command["dispatch"]["mode"] == "direct"


def test_argparse_help_names_the_variable_of_a_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEMO_TOKEN", "from-env")
    parser = argparse.ArgumentParser(prog="login")
    parser.add_argument("--token", default="from-env", help="the token (default: %(default)s)")
    [token] = export_manifest(parser)["command"]["params"]
    assert (token["help"], token["default"]) == ("the token (default: $DEMO_TOKEN)", None)
