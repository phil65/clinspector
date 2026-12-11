import enum
import pathlib
import sys
import typing

import pytest

from clinspector.synthesis.synth_clap import SCHEMA_VERSION, export_from_help, export_manifest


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


def test_export_entrypoint_errors():
    from clinspector.synthesis.synth_clap import export_entrypoint

    with pytest.raises(LookupError, match="No console_scripts entry point"):
        export_entrypoint("clap-test-no-such-script")
    with pytest.raises(LookupError, match="--from-help"):
        export_entrypoint("clap-test-no-such-script", from_help=True)
    with pytest.raises(ValueError, match="module:attr"):
        export_entrypoint("clap-test-no-such-script", app_spec="no_colon")


def test_discover_cli_object(app_module: pathlib.Path):
    import importlib

    from clinspector.synthesis.synth_clap import _discover_cli_object

    module = importlib.import_module("clap_test_app")
    # `main()` wraps the click command: found via the names its code references
    assert _discover_cli_object(module.main, module) is module.cli
    assert _discover_cli_object(module.cli, module) is module.cli
    assert _discover_cli_object(object(), sys) is None


def test_cli_main_writes_manifest(app_module: pathlib.Path, tmp_path: pathlib.Path):
    import json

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
