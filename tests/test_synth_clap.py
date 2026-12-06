import enum
import pathlib
import stat
import sys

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
    script = tmp_path / "opaque_tool"
    script.write_text(
        f"#!{sys.executable}\n"
        "import argparse\n"
        "p = argparse.ArgumentParser(prog='opaque', description='Opaque CLI tool.')\n"
        "sub = p.add_subparsers(dest='cmd')\n"
        "b = sub.add_parser('build', help='Build project')\n"
        "b.add_argument('--release', action='store_true', help='Release build')\n"
        "p.parse_args()\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)

    manifest = export_from_help(script, name="opaque", version="0.2.0")
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert manifest["name"] == "opaque"
    assert manifest["version"] == "0.2.0"
    assert "build" in manifest["command"]["subcommands"]
    build_cmd = manifest["command"]["subcommands"]["build"]
    assert build_cmd["dispatch"] == {"mode": "passthrough", "reason": "parsed from --help"}
    assert any("--release" in p["opts"] for p in build_cmd["params"])
