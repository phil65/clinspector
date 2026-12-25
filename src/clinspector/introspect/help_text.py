"""Parse raw `--help` output into a `CommandInfo`.

This is a best-effort, heuristic parser for the common help layouts of argparse, click,
typer, rich-click, cyclopts, docopt, cement, cliff, plac and fire. Use the framework introspection
(`get_cmd_info`) instead whenever the CLI object itself is available.
"""

import dataclasses
import re

from clinspector.models.commandinfo import CommandInfo
from clinspector.models.param import Param


_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
_USAGE_RE = re.compile(r"^\s*usage:\s*(.*)$", re.IGNORECASE)
_SECTION_RE = re.compile(r"^(?P<title>[A-Za-z][\w ()/-]*):\s*$")
# term and help are separated by at least two spaces (or the term is alone on its line),
# GNU programs also write `-E,  --adjust-extension`
_ENTRY_RE = re.compile(
    r"^(?P<indent>\s+)(?P<term>(?:-\S,\s{2,}(?=--))?\S(?:.*?\S)?)(?:\s{2,}(?P<help>\S.*))?$"
)
# the panels of typer, rich-click and cyclopts (with square corners on old Windows consoles)
_PANEL_TITLE_RE = re.compile(r"^\s*[╭┌]─+ (?P<title>\S.*?) ─+[╮┐]\s*$")
_PANEL_ROW_RE = re.compile(r"^\s*│ (?P<row>.*?)\s*│\s*$")
_PANEL_END_RE = re.compile(r"^\s*[╰└]─+[╯┘]\s*$")
# `<str>`, `<int range> [1<=x<=5]`, `INTEGER RANGE`, `[a|b]`
_PANEL_TYPE_RE = re.compile(r"(<.+>|[A-Z][A-Z_ ]*)( \[.+\])?|\[[^\]:|]+\|[^\]:]+\]")
_CHOICES_RE = re.compile(r"^[\[{](?P<choices>[^\]}]+[|,][^\]}]+)[\]}]$")
_TOKEN_RE = re.compile(r"\{[^}]*\}|\[[^\]]*\]|<[^>]*>|[^\s,]+")
_OPTION_RE = re.compile(r"--?[\w?#]")  # `-x`, `--long` (not a `- item` of a help text)
# `[default: x]`, or `(default: x)` as argparse's ArgumentDefaultsHelpFormatter writes it
_DEFAULT_RE = re.compile(
    r"\[default:\s*(?P<default>[^\]]*)\]|\(default:\s*(?P<argparse>(?:[^()]|\([^()]*\))*)\)",
    re.IGNORECASE,
)
# an option in a usage line, with its value or in brackets: `-n NAME`, `[-h]`, `(-a | -b)`
_USAGE_OPTION_RE = re.compile(
    r"\[-(?:[^\[\]]|\[[^\]]*\])*\]|\(-[^()]*\)|(?<!\S)-\S+(?: [^\s\[]\S*)?"
)
# `NAME`, `<NAME>`, `[NAME]`, `[NAME ...]` (argparse), `NAME...`, `[NAME]...` (click)
_USAGE_ARGUMENT_RE = re.compile(
    r"(?<!\S)(?P<optional>\[)?[<{]?(?P<name>[A-Za-z][\w.-]*?)[>}]?"
    r"(?P<several> ?\.\.\.)?(?(optional)\])(?P<more>\.\.\.)?(?!\S)"
)
_TYPE_HINTS = {
    "int": ("int", "number", "count", "num"),
    "float": ("float",),
    "path": ("file", "path", "dir"),
}


@dataclasses.dataclass
class _Entry:
    term: str
    help: str
    indent: int
    help_column: int | None = None
    children: list[_Entry] = dataclasses.field(default_factory=list)


def _section_kind(title: str) -> str | None:
    title = title.lower()
    if "example" in title:
        return None
    if "command" in title:
        return "commands"
    if "positional" in title:
        return "positional"
    if title == "arguments":
        return "arguments"
    return "options"  # argparse prints a section for every argument group, with any title


def _parse_entries(lines: list[str], *, options: bool = False) -> list[_Entry]:
    """Group indented lines into term/help entries (with nested entries for argparse).

    In option sections every line starting with `-` is an entry (clap / GNU indent
    options without a short flag deeper), unless it's in the column of the help text.
    Other deeper lines continue the help text.
    """
    entries: list[_Entry] = []
    for line in lines:
        if not (match := _ENTRY_RE.match(line)):
            continue
        indent = len(match["indent"])
        term, help_text = match["term"], match["help"] or ""
        if options:
            last = entries[-1] if entries else None
            if (
                last
                and indent > last.indent
                and (not _OPTION_RE.match(term) or indent == last.help_column)
            ):
                last.help_column = last.help_column or indent
                last.help = " ".join(t for t in (last.help, term, help_text) if t)
                continue
        elif entries:
            last = entries[-1].children[-1] if entries[-1].children else entries[-1]
            # deeply indented line without own term column: continuation of the help text
            if indent > entries[-1].indent + 4 and not help_text and not term.startswith("-"):
                last.help = f"{last.help} {term}".strip()
                continue
            if indent > entries[-1].indent:
                entries[-1].children.append(_Entry(term, help_text, indent))
                continue
        help_column = match.start("help") if help_text else None
        entries.append(_Entry(term, help_text, indent, help_column))
    return entries


def _panel_term(row: str, kind: str | None) -> tuple[str, int]:
    """Return the first columns of a panel row as one term, and where its help starts.

    Options (`--name`, `-n`, `<str>`) and arguments have up to three columns before the help.
    """
    parts: list[str] = []
    for match in re.finditer(r"\S+(?: \S+)*", row):  # two spaces between columns
        cell = match[0]
        is_type = kind != "commands" and _PANEL_TYPE_RE.fullmatch(cell)
        if parts and not is_type and not cell.startswith("-"):
            return " ".join(parts), match.start()
        if is_type and kind != "options" and parts:
            continue  # only the name of an argument
        if is_type:
            cell = re.sub(r"( RANGE)? \[.+\]$", "", cell)
            if element := re.fullmatch(r"<list\[(.+)\]>", cell):
                cell = f"<{element[1]}>"
                if parts and parts[0].startswith("-"):
                    parts[0] += "..."  # as clap marks repeatable options
            if "|" in cell:
                cell = f"[{cell[1:-1]}]"
        elif "--no-" in cell:  # cyclopts: a flag, although `FLAG --flag --no-flag` has a name
            cell = re.sub(r"^[A-Z][\w-]* (?=--)", "", cell).replace("/", " / ")
        if cell not in {"<bool>", "BOOLEAN"}:
            parts.append(cell)
    return " ".join(parts), len(row)


def _panel_section(title: str, rows: list[str], has_commands: bool) -> list[str]:
    """Return a panel as lines of a section with a title `_section_kind()` knows."""
    kind = _section_kind(title)
    if kind == "options" and not any(row.lstrip(" *").startswith("-") for row in rows):
        kind = "commands" if has_commands else "positional"  # a group with its own title
    lines = [f"{kind or 'examples'}:"]
    help_column = 0
    for raw_row in rows:
        row = raw_row.replace("* ", "  ", 1) if raw_row.startswith("* ") else raw_row  # required
        text = row.lstrip()
        indent = len(row) - len(text)
        # an option without a long form is in the second column
        if indent <= 5 or (text.startswith("-") and indent < help_column):  # noqa: PLR2004
            term, start = _panel_term(row, kind)
            help_column = start if start < len(row) else help_column
            lines.append(f"  {term:<{start}}{row[start:]}".rstrip())
        elif text:
            lines.append(f"  {' ' * max(help_column, 6)}{text}")
    return lines


def _without_panels(lines: list[str]) -> list[str]:
    """Rewrite the panels of typer, rich-click and cyclopts as sections."""
    has_commands = any(_USAGE_RE.match(line) and "COMMAND" in line for line in lines)
    result: list[str] = []
    title = None
    rows: list[str] = []
    after_panel = False
    for line in lines:
        if match := _PANEL_TITLE_RE.match(line):
            title, rows, after_panel = match["title"], [], True
        elif title and (match := _PANEL_ROW_RE.match(line)):
            rows.append(match["row"])
        elif title and _PANEL_END_RE.match(line):
            result += _panel_section(title, rows, has_commands)
            title = None
        else:  # typer indents its epilog, too
            result.append(line.strip() if after_panel else line)
    return result


def _guess_type(metavar: str) -> str:
    hint = metavar.lower()
    for type_name, words in _TYPE_HINTS.items():
        if any(w in hint for w in words):
            return type_name
    return "str"


def _is_metavar(token: str) -> bool:
    return token.startswith(("<", "[", "{")) or (token.isupper() and token[:1].isalpha())


def _default(help_text: str | None) -> str | None:
    match = _DEFAULT_RE.search(help_text or "")
    if not match or match["argparse"] == "None":
        return None
    return match["default"] if match["argparse"] is None else match["argparse"]


def _usage_arguments(usage: str) -> dict[str, Param]:
    """Return the arguments in a usage line by their names (in lower case)."""
    if "\n" in usage:  # docopt: several patterns
        return {}
    prog, _, words = usage.partition(" ")
    words = f"{words} ".partition(f" {prog} ")[0]  # clap prints further patterns below
    # the words before click's `[OPTIONS]` are the command
    before, options, after = words.partition("[OPTIONS]")
    words = _USAGE_OPTION_RE.sub(" ", after if options else before)
    params: dict[str, Param] = {}
    for match in _USAGE_ARGUMENT_RE.finditer(words):
        if match[0] in {"[ARGS]", "[ARGS...]"}:  # cyclopts: for all optional arguments
            continue
        name = match["name"].lower()
        required = not match["optional"]
        several = bool(match["several"] or match["more"])
        if required and not options and match["several"] == " ...":
            several = False  # an `argparse.REMAINDER` after it
        if param := params.get(name):  # argparse: `NAME NAME`, `NAME [NAME ...]`
            count = param.nargs if isinstance(param.nargs, int) else -1
            param.nargs = count + 1 if required and not several and count > 0 else -1
            continue
        params[name] = Param(
            name=name,
            required=required,
            nargs=-1 if several else 1,
            param_type_name="argument",
            metavar=match["name"],
        )
    return params


def _parse_option(entry: _Entry) -> Param | None:
    opts: list[str] = []
    metavar = None
    choices = None
    tokens = _TOKEN_RE.findall(entry.term)
    rest: list[str] = []
    multiple = False
    for index, token in enumerate(tokens):
        if token.startswith("-"):
            opt, _, value = token.partition("=")
            if opt.endswith("..."):  # clap: may be given several times
                opt, multiple = opt.removesuffix("..."), True
            if opt not in opts:
                opts.append(opt)
            if value:
                metavar = value.strip("<>")
        elif match := _CHOICES_RE.match(token):
            choices = re.split(r"[|,]", match["choices"])
        elif _is_metavar(token):
            metavar = token.strip("<>[]")
        elif token not in ("|", "/"):
            rest = tokens[index:]  # help text separated by a single space only
            break
    if not opts:
        return None
    long_opts = [o for o in opts if o.startswith("--")]
    name = (long_opts or opts)[0].lstrip("-").replace("-", "_")
    help_text = " ".join([*rest, entry.help]).strip() or None
    takes_value = bool(metavar or choices)
    return Param(
        name=name,
        opts=opts,
        help=help_text,
        default=_default(help_text),
        metavar=metavar,
        choices=choices,
        is_flag=not takes_value,
        multiple=multiple,
        type=("choice" if choices else _guess_type(metavar or "")) if takes_value else "bool",
    )


def _command_name(term: str, prog: str) -> str | None:
    words = term.split()
    if len(words) > 1 and words[0] in (prog, prog.removesuffix(".py"), "python"):
        words = words[1:]
    name = words[0] if words else ""
    if not name or name.startswith(("-", "<", "[")):
        return None
    return name


def _usage_block(lines: list[str]) -> tuple[str, int, int]:
    """Return the usage text and the line range it occupies (or `("", -1, -1)`)."""
    for i, line in enumerate(lines):
        if not (match := _USAGE_RE.match(line)):
            continue
        parts = [match[1].strip()] if match[1].strip() else []
        end = i + 1
        while end < len(lines) and lines[end].strip() and lines[end][:1].isspace():
            parts.append(lines[end].strip())
            end += 1
        joiner = " " if match[1].strip() else "\n"  # docopt: one usage pattern per line
        return joiner.join(parts), i, end
    return "", -1, -1


def _prog_name(usage: str, lines: list[str]) -> str:
    words = usage.split()
    if words and words[0] == "python" and len(words) > 1:
        return words[1]
    if words:
        return words[0]
    first = next((line.split()[0] for line in lines if line.strip()), "")
    return first.rstrip(".:")


def parse_help_text(text: str) -> CommandInfo:
    """Parse the `--help` output of a CLI program into a `CommandInfo`.

    Recognized sections are positional arguments (argparse subcommand lists included),
    commands, and options (every other section, except for examples).
    Subcommands are returned without params (their help pages are separate).

    Args:
        text: The help text (ANSI color codes are stripped).
    """
    lines = _without_panels(_ANSI_RE.sub("", text).expandtabs().splitlines())
    usage, usage_start, usage_end = _usage_block(lines)
    prog = _prog_name(usage, lines)

    sections: list[tuple[str | None, list[str]]] = []
    free_lines: list[tuple[int, str]] = []
    first_section = len(lines)
    current: list[str] | None = None
    for i, line in enumerate(lines):
        if usage_start <= i < usage_end:
            current = None
            continue
        if (match := _SECTION_RE.match(line)) and not line[:1].isspace():
            current = []
            sections.append((_section_kind(match["title"]), current))
            first_section = min(first_section, i)
        elif current is not None and (line[:1].isspace() or not line.strip()):
            current.append(line)
        else:
            current = None
            if line.strip():
                free_lines.append((i, line.strip()))

    # description: text between usage and the first section, else text before the usage
    # (docopt / cement put a title line first). Text after the sections is the epilog.
    after_usage = [t for i, t in free_lines if usage_end <= i < first_section]
    before_usage = [t for i, t in free_lines if i < min(usage_start % len(lines), first_section)]
    description = " ".join(after_usage or before_usage)
    epilog = " ".join(t for i, t in free_lines if i > first_section) or None
    params: list[Param] = []
    subcommands: dict[str, CommandInfo] = {}
    usage_arguments = _usage_arguments(usage)
    # argparse prints an `argparse.REMAINDER` without its name, cyclopts all optional arguments
    others = re.search(r"[^}\]] \.\.\.$|\[ARGS(\.\.\.)?\]$", usage)

    def add_command(name: str | None, help_text: str) -> None:
        if name and name not in subcommands:
            subcommands[name] = CommandInfo(name=name, description=help_text)

    for title_kind, section_lines in sections:
        kind = title_kind
        if kind == "arguments":  # some programs list their options below this title
            has_options = any(line.lstrip().startswith("-") for line in section_lines)
            kind = "options" if has_options else "positional"
        entries = _parse_entries(section_lines, options=kind == "options")
        for entry in entries:
            if kind == "options":
                if param := _parse_option(entry):
                    params.append(param)
            elif kind == "commands":
                add_command(_command_name(entry.term, prog), entry.help)
            elif kind == "positional":
                if (match := _CHOICES_RE.match(entry.term)) or (
                    entry.term.startswith("{") and entry.term.endswith("}") and entry.children
                ):  # argparse subparsers
                    for child in entry.children:
                        add_command(_command_name(child.term, prog), child.help)
                    if match:
                        for name in re.split(r"[|,]", match["choices"]):
                            add_command(name.strip(), "")
                else:
                    name = entry.term.split()[0].removesuffix("...").strip("<>[]").lower()
                    param = usage_arguments.pop(name, None) or Param(
                        name=name,
                        required=not others,
                        nargs=-1 if others and "..." in others[0] else 1,
                        param_type_name="argument",
                        metavar=entry.term,
                    )
                    param.help = entry.help or None
                    param.default = _default(entry.help)
                    params.append(param)

    if "[OPTIONS]" in usage:  # click lists arguments in the usage only
        known = {p.name for p in params}
        is_command = re.compile(r"(sub)?command\d*|args").fullmatch  # `COMMAND [ARGS]...`
        params[:0] = [
            p
            for name, p in usage_arguments.items()
            if name.replace("-", "_") not in known and not (subcommands and is_command(name))
        ]
    return CommandInfo(
        name=prog,
        description=description,
        usage=usage,
        params=params,
        subcommands=subcommands,
        epilog=epilog,
    )
