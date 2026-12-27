"""Round-trip tests: CommandInfo -> framework app -> CommandInfo."""

import argparse
import dataclasses
from typing import Any

import pytest

from clinspector import CommandInfo, Param, get_cmd_info


def _info() -> CommandInfo:
    build_params = [
        Param(name="target", param_type_name="argument", required=True, help="Target"),
        Param(name="mode", opts=["--mode"], choices=["fast", "slow"], default="fast"),
        Param(name="tag", opts=["-t", "--tag"], multiple=True, help="Tags"),
        Param(name="dry_run", opts=["--dry-run"], is_flag=True, help="Dry run"),
    ]
    root_params = [Param(name="verbose", opts=["-v", "--verbose"], is_flag=True, count=True)]
    build = CommandInfo(name="build", description="Build it.", params=build_params)
    return CommandInfo(
        name="tool", description="Tool.", params=root_params, subcommands={"build": build}
    )


def _check_roundtrip(app: Any, *, choices: bool = True) -> None:
    info = get_cmd_info(app)
    assert info
    assert info.name == "tool"
    build = info["build"]
    assert build.description == "Build it."
    params = {p.name.replace("-", "_"): p for p in build.params}
    assert params["target"].param_type_name == "argument"
    assert params["target"].required
    assert params["mode"].opts == ["--mode"]
    if choices:
        assert params["mode"].choices == ["fast", "slow"]
    assert params["tag"].multiple
    assert set(params["tag"].opts) == {"-t", "--tag"}
    assert params["dry_run"].is_flag


def _recorder() -> tuple[list[tuple[str, dict[str, Any]]], Any]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(info: CommandInfo, values: dict[str, Any]) -> None:
        calls.append((info.name, values))

    return calls, handler


BUILD_VALUES = {"target": "x", "mode": "fast", "tag": ["a"], "dry_run": True}


def test_click():
    pytest.importorskip("click")
    from click.testing import CliRunner

    from clinspector.synthesis.synth_click import create_group

    _check_roundtrip(create_group(_info()))
    calls, handler = _recorder()
    group = create_group(_info(), handler=handler)
    result = CliRunner().invoke(group, ["-vv", "build", "x", "--tag", "a", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert calls == [("tool", {"verbose": 2}), ("build", {**BUILD_VALUES, "tag": ("a",)})]


def test_typer():
    pytest.importorskip("typer")
    from typer.testing import CliRunner

    from clinspector.synthesis.synth_typer import create_app

    calls, handler = _recorder()
    app = create_app(_info(), handler=handler)
    _check_roundtrip(app)
    result = CliRunner().invoke(app, ["-vv", "build", "x", "--tag", "a", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert calls == [("tool", {"verbose": 2}), ("build", BUILD_VALUES)]


@pytest.mark.parametrize(
    ("param", "args", "expected"),
    [
        (Param(name="inc", opts=["--inc"], multiple=True), ["--inc=a", "--inc=b"], ["a", "b"]),
        (Param(name="inc", opts=["--inc"], nargs=2), ["--inc", "a", "b"], ("a", "b")),
    ],
    ids=["multiple", "nargs"],
)
def test_typer_choices_with_several_values(param: Param, args: list[str], expected: Any):
    pytest.importorskip("typer")
    from typer.testing import CliRunner

    from clinspector.synthesis.synth_typer import create_app

    param.choices = ["a", "b"]
    calls, handler = _recorder()
    app = create_app(CommandInfo(name="tool", params=[param]), handler=handler)
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert calls == [("tool", {"inc": expected})]
    result = CliRunner().invoke(app, [*args[:-1], args[-1].replace("b", "c")])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "is not one of" in result.output


def test_argparse():
    from clinspector.synthesis.synth_argparse import create_parser

    parser = create_parser(_info())
    _check_roundtrip(parser)
    ns = parser.parse_args(["-vv", "build", "x", "-t", "a", "-t", "b", "--dry-run"])
    assert ns.verbose == 2  # noqa: PLR2004
    assert ns.tag == ["a", "b"]
    assert ns.dry_run
    assert ns.mode == "fast"


def test_cleo():
    pytest.importorskip("cleo")
    from cleo.testers.application_tester import ApplicationTester

    from clinspector.synthesis.synth_cleo import create_app

    _check_roundtrip(create_app(_info()), choices=False)  # cleo has no choices
    calls, handler = _recorder()
    app = create_app(_info(), handler=handler)
    app.auto_exits(False)
    assert ApplicationTester(app).execute("build x --tag a --dry-run") == 0
    assert calls == [("build", BUILD_VALUES)]


def test_cappa():
    cappa = pytest.importorskip("cappa")
    from clinspector.synthesis.synth_cappa import create_class

    cls = create_class(_info())
    _check_roundtrip(cls)
    parsed = cappa.parse(cls, argv=["-v", "build", "x", "--mode", "slow", "-t", "a"])
    assert parsed.verbose == 1
    assert parsed.subcommand.target == "x"
    assert parsed.subcommand.mode == "slow"
    assert parsed.subcommand.tag == ["a"]

    calls, handler = _recorder()
    cls = create_class(_info(), handler=handler)
    cappa.invoke(cls, argv=["build", "x", "-t", "a", "--dry-run"])
    assert calls == [("build", BUILD_VALUES)]


@pytest.mark.parametrize("names", [["-?", "-h", "--help"], ["--hilfe"]])
@pytest.mark.parametrize("framework", ["click", "typer", "decorator"])
def test_help_option_with_other_names(names: list[str], framework: str):
    """It was taken for an option of the app: two `--help` options, or one that does nothing."""
    click = pytest.importorskip("click")
    typer = pytest.importorskip("typer")
    pytest.importorskip("cappa")
    from click.testing import CliRunner

    from clinspector.synthesis import synth_argparse, synth_cappa, synth_clap, synth_click

    app = click.Command("tool")
    if framework == "click":
        app.context_settings["help_option_names"] = names
    elif framework == "decorator":
        app = click.help_option(*names)(app)
        app.add_help_option = False
    else:
        settings = {"help_option_names": names}
        app = typer.Typer(name="tool", context_settings=settings, add_completion=False)
        app.command()(lambda: None)
    info = get_cmd_info(app)
    assert info
    (param,) = info.params
    assert set(param.opts) == set(names)

    parser = synth_argparse.create_parser(info)
    parser.color = False  # also with FORCE_COLOR, as in CI
    help_text = parser.format_help()
    assert "-h, --help" in help_text
    assert "--hilfe" not in help_text
    result = CliRunner().invoke(synth_click.create_group(info), ["--help"])
    assert result.output.count("--") == 1  # only click's own option
    assert not dataclasses.fields(synth_cappa.create_class(info))
    assert synth_clap.export_manifest(app, name="tool")["command"]["params"] == []


def test_argparse_percent_in_help():
    from clinspector.synthesis.synth_argparse import create_parser

    info = CommandInfo(
        name="tool",
        params=[Param(name="cpu", opts=["--cpu"], help="use 50% of the cpu")],
        subcommands={"run": CommandInfo(name="run", description="run at 100%")},
    )
    parser = create_parser(info)  # argparse rejects a bare "%" in help strings
    assert "use 50% of the cpu" in parser.format_help()
    assert "run at 100%" in parser.format_help()
    roundtrip = get_cmd_info(parser)
    assert roundtrip
    assert roundtrip.params[1].help == "use 50% of the cpu"
    assert roundtrip["run"].description == "run at 100%"


def test_cappa_list_default():
    cappa = pytest.importorskip("cappa")
    from clinspector.synthesis.synth_cappa import create_class

    info = CommandInfo(
        name="tool",
        params=[Param(name="tag", opts=["--tag"], multiple=True, default=("a", "b"))],
    )
    cls = create_class(info)  # dataclasses reject a list as a plain default
    first = cappa.parse(cls, argv=[])
    assert first.tag == ["a", "b"]
    first.tag.append("c")
    assert cappa.parse(cls, argv=[]).tag == ["a", "b"]


def _deprecated_info() -> CommandInfo:
    params = [
        Param(name="old", opts=["--old"], help="Old.", deprecated=True),
        Param(name="new", opts=["--new"], help="New."),
    ]
    return CommandInfo(name="tool", params=params)


def _deprecated_params(app: Any) -> dict[str, Param]:
    info = get_cmd_info(app)
    assert info
    return {p.name: p for p in info.params}


def test_argparse_deprecated_param(capsys: pytest.CaptureFixture[str]):
    from clinspector.synthesis.synth_argparse import create_parser

    parser = create_parser(_deprecated_info())
    params = _deprecated_params(parser)
    assert params["old"].deprecated
    assert not params["new"].deprecated
    parser.parse_args(["--old", "x"])
    assert "'--old' is deprecated" in capsys.readouterr().err


def test_click_deprecated_param():
    pytest.importorskip("click")
    from clinspector.synthesis.synth_click import create_group

    params = _deprecated_params(create_group(_deprecated_info()))
    assert params["old"].deprecated
    assert params["old"].help == "Old. (DEPRECATED)"
    assert not params["new"].deprecated
    # click's label in an introspected help is not added a second time, its message is kept
    info = CommandInfo(
        name="tool",
        params=[
            Param(name="old", opts=["--old"], help="Old. (DEPRECATED: Use --new.)", deprecated=True)
        ],
    )
    group = create_group(info)
    assert group.params[0].deprecated == "Use --new."
    assert _deprecated_params(group)["old"].help == "Old. (DEPRECATED: Use --new.)"


def test_click_deprecated_required_param():
    pytest.importorskip("click")
    from clinspector.synthesis.synth_click import create_group

    info = CommandInfo(
        name="tool", params=[Param(name="old", opts=["--old"], required=True, deprecated=True)]
    )
    group = create_group(info)  # click rejects required deprecated parameters
    assert not group.params[0].deprecated


def test_cappa_deprecated_param():
    pytest.importorskip("cappa")
    from clinspector.synthesis.synth_cappa import create_class

    params = _deprecated_params(create_class(_deprecated_info()))
    assert params["old"].deprecated
    assert not params["new"].deprecated


def test_click_keeps_case_insensitive_choices():
    pytest.importorskip("click")
    from click.testing import CliRunner

    from clinspector.synthesis.synth_click import create_group

    info = _info()
    info["build"].params[1].case_sensitive = False
    calls, handler = _recorder()
    group = create_group(info, handler=handler)
    result = CliRunner().invoke(group, ["build", "x", "--mode", "SLOW"])
    assert result.exit_code == 0, result.output
    assert calls[-1][1]["mode"] == "slow"
    assert get_cmd_info(create_group(info))["build"].params[1].case_sensitive is False  # type: ignore[index]


@pytest.mark.parametrize("framework", ["click", "typer"])
def test_introspected_arguments_stay_arguments(framework: str):
    """Click and typer list the name of an argument as its `opts`."""
    pytest.importorskip("cleo")
    click = pytest.importorskip("click")
    typer = pytest.importorskip("typer")
    from typer.main import get_command

    from clinspector.synthesis import synth_argparse, synth_cleo, synth_click, synth_typer

    def cp(src: str, version: str) -> None: ...

    if framework == "click":
        tool = click.Group("tool")
        tool.command("cp")(click.argument("src")(click.argument("version")(cp)))
    else:
        tool = typer.Typer(name="tool")
        tool.callback()(lambda: None)
        tool.command("cp")(cp)
    info = get_cmd_info(tool)
    assert info
    apps = [
        synth_click.create_group(info),
        get_command(synth_typer.create_app(info)),
        synth_argparse.create_parser(info),
        synth_cleo.create_app(info),
    ]
    for app in apps:
        synthesized = get_cmd_info(app, "cp")
        assert synthesized
        arguments = {p.name for p in synthesized.params if not p.is_option}
        assert arguments == {"src", "version"}
        assert "src" not in {p.name for p in synthesized.params if p.is_option}


def test_argparse_hidden_command():
    from clinspector.synthesis.synth_argparse import create_parser

    commands = [
        CommandInfo(name="build", description="Build it."),
        CommandInfo(name="internal", description="Not for users.", hidden=True),
    ]
    info = CommandInfo(name="tool", subcommands={c.name: c for c in commands})
    help_text = create_parser(info).format_help()
    assert "Build it." in help_text
    assert "SUPPRESS" not in help_text
    assert "Not for users." not in help_text


def test_cleo_app_from_click():
    """Click's `--help`, and options that share a name with one of Cleo, made every command fail."""
    click = pytest.importorskip("click")
    pytest.importorskip("cleo")
    from cleo.testers.application_tester import ApplicationTester

    from clinspector.synthesis.synth_cleo import create_app

    @click.group()
    def tool() -> None: ...

    @tool.command()
    @click.option("-n", "--name")
    @click.option("-v", "--verbosity", is_flag=True)
    @click.option("-q", "--quiet", "--silent", is_flag=True)
    @click.option("verbose", "--debug", is_flag=True)
    @click.option("loud", "--verbose", is_flag=True)
    @click.argument("version")
    def greet(**kwargs: Any) -> None: ...

    info = get_cmd_info(tool)
    assert info
    calls, handler = _recorder()
    app = create_app(info, handler=handler)
    app.auto_exits(False)
    assert "tool" not in app.all()  # the root command has no own params
    tester = ApplicationTester(app)
    assert tester.execute("greet 1.0 --name Al --silent -vn") == 0, tester.io.fetch_error()
    # `-v` and `-n` are Cleo's, `--verbose` as well
    values = {"name": "Al", "verbosity": False, "quiet": True, "verbose": False, "version": "1.0"}
    assert calls == [("greet", values)]


def _run_apps(info: CommandInfo, command_line: str) -> dict[str, dict[str, Any]]:
    """Run the command `run` of all generated apps, return its values by framework."""
    cappa = pytest.importorskip("cappa")
    pytest.importorskip("cleo")
    pytest.importorskip("click")
    pytest.importorskip("typer")
    from cleo.testers.application_tester import ApplicationTester
    from click.testing import CliRunner
    import typer.testing

    from clinspector.synthesis import (
        synth_argparse,
        synth_cappa,
        synth_cleo,
        synth_click,
        synth_typer,
    )

    result: dict[str, dict[str, Any]] = {}

    def handler_for(framework: str) -> Any:
        def handler(cmd_info: CommandInfo, values: dict[str, Any]) -> None:
            if cmd_info.name == "run":
                result[framework] = values

        return handler

    argv = command_line.split()
    namespace = synth_argparse.create_parser(info).parse_args(argv)
    result["argparse"] = {k: v for k, v in vars(namespace).items() if k != "command"}
    CliRunner().invoke(synth_click.create_group(info, handler_for("click")), argv)
    app = synth_typer.create_app(info, handler_for("typer"))
    typer.testing.CliRunner().invoke(app, argv)
    cappa.invoke(synth_cappa.create_class(info, handler_for("cappa")), argv=argv)
    cleo_app = synth_cleo.create_app(info, handler_for("cleo"))
    cleo_app.auto_exits(False)
    ApplicationTester(cleo_app).execute(command_line)
    return result


def _check_apps(info: CommandInfo, command_line: str, expected: dict[str, Any]) -> None:
    frameworks = ("argparse", "click", "typer", "cappa", "cleo")
    assert _run_apps(info, command_line) == dict.fromkeys(frameworks, expected)


def test_flag_with_only_a_negative_name():
    """`--no-cache` without `--cache` was a positional argument."""
    click = pytest.importorskip("click")

    @click.group()
    def tool() -> None: ...

    @tool.command()
    @click.option("cache", " /--no-cache", default=True, help="Without the cache.")
    def run(cache: bool) -> None: ...

    info = get_cmd_info(tool)
    assert info
    assert info["run"].params[0].opt_str == "`--no-cache`"
    _check_apps(info, "run", {"cache": True})
    _check_apps(info, "run --no-cache", {"cache": False})


@pytest.mark.parametrize("with_handler", [False, True])
def test_typer_single_command(with_handler: bool):
    """It was the callback of a group without commands: `Missing command.`."""
    pytest.importorskip("typer")
    from typer.testing import CliRunner

    from clinspector.synthesis.synth_typer import create_app

    params = [Param(name="who", param_type_name="argument", required=True)]
    info = CommandInfo(name="greet", description="Greet.", epilog="Bye.", params=params)
    calls, handler = _recorder()
    app = create_app(info, handler=handler if with_handler else None)
    result = CliRunner().invoke(app, ["world"])
    assert result.exit_code == 0, result.output
    assert calls == ([("greet", {"who": "world"})] if with_handler else [])
    roundtrip = get_cmd_info(app)
    assert roundtrip
    assert (roundtrip.name, roundtrip.description, roundtrip.epilog) == ("greet", "Greet.", "Bye.")
    assert roundtrip.usage.startswith("greet [OPTIONS]")


@pytest.mark.parametrize("path", [["build"], ["image", "build"]])
def test_typer_group_with_one_command(path: list[str]):
    """Typer dropped the name of the command if there was no handler."""
    pytest.importorskip("typer")
    from typer.testing import CliRunner

    from clinspector.synthesis.synth_typer import create_app

    info = CommandInfo(
        name="build", params=[Param(name="src", param_type_name="argument", required=True)]
    )
    for name in reversed(["tool", *path[:-1]]):
        info = CommandInfo(name=name, subcommands={info.name: info})
    app = create_app(info)
    result = CliRunner().invoke(app, [*path, "x"])
    assert result.exit_code == 0, result.output
    roundtrip = get_cmd_info(app)
    assert roundtrip
    assert roundtrip.name == "tool"
    assert list(roundtrip.subcommands) == path[:1]


def _argparse_run_command() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser("tool")
    return parser, parser.add_subparsers(dest="command").add_parser("run")


def test_flags_store_their_value():
    """All flags stored `True`, so `--no-cache` had no effect."""
    parser, run = _argparse_run_command()
    run.add_argument("--no-cache", dest="cache", action="store_false")
    run.add_argument("--upper", dest="mode", action="store_const", const="upper")
    run.add_argument("--fast", dest="level", action="store_const", const=3, default=1)
    run.add_argument("--all", dest="parts", action="store_const", const=["a", "b"], default=["a"])
    run.add_argument("--dry-run", action="store_true")
    info = get_cmd_info(parser)
    assert info
    for command_line in ("run", "run --no-cache --upper --fast --all --dry-run"):
        expected = vars(parser.parse_args(command_line.split()))
        del expected["command"]
        _check_apps(info, command_line, expected)


@pytest.mark.parametrize("default", [None, ("b",)])
def test_repeated_flag_value(default: tuple[str, ...] | None):
    pytest.importorskip("click")
    from click.testing import CliRunner

    from clinspector.synthesis import synth_argparse, synth_click

    param = Param(
        name="x", opts=["--add"], is_flag=True, multiple=True, flag_value="a", default=default
    )
    info = CommandInfo(name="tool", params=[param], subcommands={"run": CommandInfo(name="run")})
    namespace = synth_argparse.create_parser(info).parse_args(["--add", "--add", "run"])
    assert namespace.x == [*(default or ()), "a", "a"]
    calls, handler = _recorder()
    group = synth_click.create_group(info, handler=handler)
    result = CliRunner().invoke(group, ["--add", "--add", "run"])
    assert result.exit_code == 0, result.output
    assert calls[0] == ("tool", {"x": ("a", "a")})


def test_param_names_that_are_no_identifiers():
    """Cleo has names like `dry-run`, argparse such as `from`."""
    parser, run = _argparse_run_command()
    run.add_argument("--dry-run", dest="dry-run", action="store_true")
    for name in ("from", "class", "2fa", "subcommand"):
        run.add_argument(f"--{name}")
    info = get_cmd_info(parser)
    assert info
    expected = {"dry-run": True, "from": "a", "class": "b", "2fa": "c", "subcommand": None}
    _check_apps(info, "run --dry-run --from a --class b --2fa c", expected)


def test_identifiers_of_param_names():
    from clinspector.synthesis import identifiers

    names = ["dry-run", "dry_run", "x", "x", "a.b", "from", "2fa", "", "größe", "subcommand"]
    assert identifiers(names, reserved=["subcommand"]) == [
        "dry_run",
        "dry_run_2",
        "x",
        "x_2",
        "a__b",
        "from_",
        "_2fa",
        "_",
        "größe",
        "subcommand_2",
    ]


@pytest.mark.parametrize(
    ("command_line", "transform", "color"),
    [
        ("run", "upper", "auto"),
        ("run --lower", "lower", "auto"),
        ("run --upper --no-color", "upper", "never"),
        ("run --lower --color always", "lower", "always"),
    ],
)
def test_options_that_share_a_name(command_line: str, transform: str, color: str):
    parser, run = _argparse_run_command()
    const: dict[str, Any] = {"dest": "transform", "action": "store_const"}
    run.add_argument("--upper", **const, const="upper", default="upper")
    run.add_argument("--lower", **const, const="lower")
    run.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    run.add_argument("--no-color", dest="color", action="store_const", const="never")
    info = get_cmd_info(parser)
    assert info
    _check_apps(info, command_line, {"transform": transform, "color": color})


def test_cappa_options_that_share_a_name_have_one_field():
    cappa = pytest.importorskip("cappa")
    from clinspector.synthesis.synth_cappa import create_class

    params = [
        Param(name="color", opts=["--color"], is_flag=True, flag_value=True, default=True),
        Param(name="color", opts=["--no-color"], is_flag=True, flag_value=False, default=True),
    ]
    cls = create_class(CommandInfo(name="tool", params=params))
    values = [cappa.parse(cls, argv=argv).color for argv in ([], ["--color"], ["--no-color"])]
    assert values == [True, True, False]
    info = get_cmd_info(cls)
    assert info
    assert [(p.name, p.opts, p.flag_value) for p in info.params] == [
        ("color", ["--color"], True),
        ("color", ["--no-color"], False),
    ]


def test_cappa_choices_of_options_that_share_a_name():
    cappa = pytest.importorskip("cappa")
    from clinspector.synthesis.synth_cappa import create_class

    params = [
        Param(name="color", opts=["--color"], choices=["auto", "always"], default="auto"),
        Param(name="color", opts=["--no-color"], is_flag=True, flag_value="never"),
    ]
    cls = create_class(CommandInfo(name="tool", params=params))
    assert cappa.parse(cls, argv=["--no-color"]).color == "never"
    with pytest.raises(cappa.Exit):
        cappa.parse(cls, argv=["--color", "other"])
