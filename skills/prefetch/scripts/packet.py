"""Build a context packet (PREFETCH.md) for an agent: the code and tests its brief names, with line numbers."""
import argparse
from datetime import datetime, timezone
import fnmatch
import json
import os
from pathlib import Path
import re
import sys

MAX_FILE_BYTES = 1_000_000
MAX_TEST_LINES = 5
MAX_LINE_CHARS = 240  # a longer line is cut, with a note
NARROWER_SPANS = (20, 15, 12)  # tried in turn when the packet is too large, before an excerpt is dropped
DEFAULT_TESTS = ("tests/**/*.py", "**/test_*.py", "**/*_test.py", "**/*.test.*", "**/*.spec.*")
MARKER = "# Context packet (built by prefetch packet.py)"
SHELL_LINE = ("Shell: write paths with forward slashes (`python C:/work/x.py`); the Bash tool halves doubled "
              "backslashes, so write such text to a file and run it.\n")
NOTE_BYTES = 60_000             # over this, the scripts' output recommends a bare-agents run
SEVERAL_AGENTS_BYTES = 300_000  # over this, more than one agent's packet: plan several agents


def size_note(nbytes, files):
    """The note a script adds when a reading is big, or None up to NOTE_BYTES. It recommends; it never refuses."""
    if nbytes <= NOTE_BYTES:
        return None
    note = (f"Note: this reading is {nbytes:,} bytes in {files:,} file{'' if files == 1 else 's'}. "
            "A chat that reads it itself carries it on every later call, so a bare-agents run is recommended: "
            "plan it, one brief for each agent.")
    if nbytes > SEVERAL_AGENTS_BYTES:
        note += " That is more than one agent's packet, so plan several agents."
    return note


def on_windows():
    return os.name == "nt"
# Keep punctuation in folder names (including Windows sandbox directories).
# Splitting at '#' could select a different file with the same trailing path.
PATH_RX = re.compile(
    r"(?<![\w@.\-/\\:])((?:[A-Za-z]:)?(?:[\w.\-\[\]+~#!{}]*[/\\])*[\w.\-\[\]+~]+)(?::(\d+))?"
)


KNOWN_EXT = frozenset("""py pyi pyw ipynb js mjs cjs ts tsx jsx vue svelte md markdown rst txt json jsonl ps1 psm1 psd1
    bat cmd sh bash zsh fish toml yml yaml ini cfg conf env sql html htm css scss less xml csv tsv go rs java kt kts
    scala c h cc cpp cxx hpp hh cs fs vb rb php swift m mm lua pl pm r dart ex exs erl hs ml clj gradle tf proto
    graphql gql lock pem key pfx token""".split())
BARE_NAMES = frozenset("""Makefile Dockerfile Containerfile Jenkinsfile Procfile Gemfile Rakefile Justfile
    .gitignore .gitattributes .editorconfig""".split())


def names_a_file(path, line):
    """A token is a file name when it ends in an extension and has a folder, a line or a known extension.

    That keeps v1.2.3, e.g., os.path and attribute names like site_file.check_bytes out of a packet.
    """
    name = re.split(r"[/\\]", path)[-1]
    if name in BARE_NAMES:
        return True
    if looks_secret(name):
        # Listed so the reader sees it was left out. The bare words are prose far more often than a file name.
        return path.lower() not in ("secrets", "credentials") or line is not None
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem.strip(".") or not re.fullmatch(r"[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*", ext):
        return False
    return bool(re.search(r"[/\\]", path)) or line is not None or ext.lower() in KNOWN_EXT


SECRET_NAMES = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "*.jks", "*.keystore", "*.kdbx",
                "id_rsa*", "credentials*", "secrets*", "*.token", "token.json", "tokens.json", "client_secret*.json",
                "service-account*.json", ".netrc", ".npmrc", ".pypirc")
SECRET_FOLDERS = frozenset(("credentials", ".ssh", ".aws", ".gnupg"))
SECRET_REASON = "looks like a secret; not opened"
SKIP_FOLDERS = frozenset((".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".nox",
                          ".mypy_cache", ".pytest_cache", ".ruff_cache"))


def looks_secret(name):
    return any(fnmatch.fnmatchcase(name.lower(), pattern) for pattern in SECRET_NAMES)


def secret_path(parts):
    """True when the file name looks like a secret or any folder on the way is a secret folder."""
    parts = [p for p in parts if p not in ("", ".")]
    return bool(parts) and (looks_secret(parts[-1]) or any(p.lower() in SECRET_FOLDERS for p in parts[:-1]))


def mentions(text):
    """(as written, path, line or None) for each file-like token in the brief, in order of mention."""
    found = []
    for m in PATH_RX.finditer(text):
        path = m.group(1).rstrip(".")
        line = int(m.group(2)) if m.group(2) else None
        if names_a_file(path, line):
            found.append((f"{path}:{line}" if line else path, path, line))
    return found


def locate(root, path):
    """(path relative to root, None) for a file under the resolved root, or (None, reason)."""
    norm = path.replace("\\", "/")
    if norm.startswith("/") or re.match(r"[A-Za-z]:", norm):
        return None, "absolute path; only paths under the root are read"
    if secret_path(norm.split("/")):
        return None, SECRET_REASON
    target = (root / norm).resolve()
    if not target.is_relative_to(root):
        return None, "outside the root"
    rel = target.relative_to(root)
    if secret_path(rel.parts):  # a link with an innocent name can point at a secret
        return None, SECRET_REASON
    if not target.is_file():
        return None, "not found"
    size = target.stat().st_size
    if size > MAX_FILE_BYTES:
        return None, f"too large ({size} bytes; the limit is {MAX_FILE_BYTES})"
    return rel.as_posix(), None


def walk(root):
    """Every file under root as a sorted relative POSIX path, without following links into folders and
    without entering secret folders or tool caches."""
    found = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SECRET_FOLDERS and d not in SKIP_FOLDERS)
        base = Path(folder).relative_to(root)
        found.extend((base / name).as_posix() for name in names)
    return sorted(found)


def glob_rx(pattern):
    """A glob over relative POSIX paths: ** spans folders (and **/ may match none), * and ? stay inside one."""
    pattern, out, i = pattern.replace("\\", "/").removeprefix("./"), [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            out.append({"*": "[^/]*", "?": "[^/]"}.get(pattern[i]) or re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def test_mentions(root, tree, globs, wanted):
    """[(test path, [(line number, text)])] for test files that mention a named file's stem: sorted, 5 lines each."""
    stems = sorted({Path(rel).stem for rel in wanted})
    if not stems:
        return []
    word = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(s) for s in stems) + r")(?!\w)")
    patterns = [glob_rx(g) for g in globs]
    found = []
    for rel in tree:
        if rel in wanted or not any(p.match(rel) for p in patterns):
            continue
        rel, reason = locate(root, rel)
        if rel is None:
            continue
        body, reason, _ = read_lines(root / rel)
        if body is None:
            continue
        hits = [(n, text) for n, text in enumerate(body, 1) if word.search(text)][:MAX_TEST_LINES]
        if hits:
            found.append((rel, hits))
    return found


def read_lines(p):
    """(lines, None, invalid UTF-8?) for a text file, or (None, reason, False) for a binary one."""
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        return None, "binary file", False
    try:
        text, bad = data.decode("utf-8"), False
    except UnicodeDecodeError:
        text, bad = data.decode("utf-8", errors="replace"), True
    out = text.removeprefix("\ufeff").split("\n")
    if out and out[-1] == "":
        out.pop()
    return [line.rstrip("\r") for line in out], None, bad


def merge(ranges):
    """Sorted ranges, with overlapping or touching ones joined."""
    out = []
    for lo, hi in sorted(ranges):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def ranges_for(asked, length, span):
    ranges = []
    for line in asked:
        if line is None:
            ranges.append((1, min(length, 2 * span)))
        else:
            ranges.append((max(1, line - span), min(length, line + span)))
    return merge(ranges)


def decode(data):
    """(text, invalid?) from UTF-8 (with or without BOM) or UTF-16 with a BOM."""
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return data.decode(encoding), False
    except UnicodeDecodeError:
        return data.decode(encoding, errors="replace"), True


def build(root, brief, commands, span, globs, max_bytes, clock):
    if not brief.is_file():
        raise ValueError(f"brief not found: {brief}")
    if not root.is_dir():
        raise ValueError(f"root folder not found: {root}")
    text, bad_brief = decode(brief.read_bytes())
    if not text.strip():
        raise ValueError(f"the brief is empty: {brief}")
    named = mentions(text)
    if not named:
        raise ValueError("the brief names no file (write each as path or path:line)")
    root = root.resolve()
    tree = walk(root)
    found = gather(root, tree, named)
    if not found.wanted:
        why = "; ".join(f"`{w}`: {r}" for w, r in {**found.missing, **found.skipped}.items())
        raise ValueError(f"none of the files the brief names could be read under the root ({why})")
    narrower = [s for s in NARROWER_SPANS if s < span]
    excerpts = excerpts_for(found, span)
    tests = [(rel, f"`{rel}` (test mentions)", [(f"`{rel}`", hits)])
             for rel, hits in test_mentions(root, tree, globs, found.wanted)]
    when = clock().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    dropped = []  # labels, in the order they were dropped
    while True:
        text = render(brief.name, when, commands, excerpts, tests, found.missing, found.skipped, dropped, max_bytes)
        if len(text.encode("utf-8")) <= max_bytes:
            break
        if not (tests or excerpts):
            raise ValueError(f"--max-bytes {max_bytes} is too small even for the packet's header and notes "
                             f"({len(text.encode('utf-8'))} bytes).")
        if not tests and narrower:  # narrower windows on every named place before any of them is dropped
            excerpts = excerpts_for(found, span, narrower.pop(0))
            continue
        dropped.append((tests or excerpts).pop()[1])  # the lowest priority goes first: tests, then the last excerpt
    bad = (["the brief"] if bad_brief else []) + [rel for rel in found.wanted if found.loaded[rel][2]]
    warning = ("Bytes that are not valid UTF-8 were replaced in: " + ", ".join(bad)) if bad else ""
    named_bytes = sum((root / rel).stat().st_size for rel in found.wanted)
    return (text, list(dict.fromkeys(rel for rel, _, _ in excerpts)), [rel for rel, _, _ in tests],
            [d.replace("`", "") for d in dropped], warning, (named_bytes, len(found.wanted)))


class Found:
    """What the brief's mentions resolved to, each in order of first mention."""

    def __init__(self):
        self.wanted = {}  # rel path -> lines asked for (None for no line)
        self.loaded = {}  # rel path -> (lines, reason, invalid UTF-8?)
        self.by_name = {}  # rel path -> the path as the brief wrote it, for files it found only by name
        self.direct = set()  # rel paths the brief names in a way that resolves as written
        self.missing = {}  # as written -> what the search by name found
        self.skipped = {}  # as written -> why it is left out


def gather(root, tree, named):
    found = Found()
    for written, path, line in named:
        rel, reason = locate(root, path)
        if reason == "not found":
            name = re.split(r"[/\\]", path)[-1]
            hits = [p for p in tree if p.rpartition("/")[2] == name]
            if len(hits) != 1:
                found.missing.setdefault(written, f"{len(hits)} files have that name: "
                                         + ", ".join(f"`{h}`" for h in hits)
                                         if hits else "no file has that name under the root")
                continue
            rel, reason = locate(root, hits[0])
            if rel is not None:
                found.by_name.setdefault(rel, path)
        elif rel is not None:
            found.direct.add(rel)
        if rel is not None:
            if rel not in found.loaded:
                found.loaded[rel] = read_lines(root / rel)
            reason = found.loaded[rel][1]
        if reason:
            found.skipped.setdefault(written, reason)
            continue
        length = len(found.loaded[rel][0])
        if line is not None and line > length > 0:
            found.skipped.setdefault(written, f"line {line} is past the end of the file ({length} lines)")
            line = None
        found.wanted.setdefault(rel, []).append(line)
    return found


def excerpts_for(found, span, narrow=None):
    """[(rel path, label, [(heading, [(line number, text)])])], most important first.

    Each excerpt is one range as asked (within span of the named lines) and is dropped whole under its label.
    With narrow, it shows only the lines within narrow of each named line in that range.
    """
    excerpts = []
    for rel, asked in found.wanted.items():
        body = found.loaded[rel][0]
        if not body:
            excerpts.append((rel, f"`{rel}` is empty", [(f"`{rel}` is empty", [])]))
            continue
        note = "" if rel in found.direct else f" (found by name; the brief says `{found.by_name[rel]}`)"
        for lo, hi in ranges_for(asked, len(body), span):
            inside = [n for n in asked if n is None or lo <= n <= hi]
            parts = [(lo, hi)] if narrow is None else ranges_for(inside, len(body), narrow)
            excerpts.append((rel, f"`{rel}` lines {lo}-{hi} of {len(body)}{note}",
                             [(f"`{rel}` lines {a}-{b} of {len(body)}{note}",
                               [(i, body[i - 1]) for i in range(a, b + 1)]) for a, b in parts]))
    return excerpts


def fence(text):
    """A code fence longer than any run of backticks in the text, so the text cannot close it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def block(text):
    f = fence(text)
    return f"{f}\n{text}\n{f}\n"


def clip(text):
    """A line cut to MAX_LINE_CHARS, with a note of how much was left out, so one minified line cannot fill a packet."""
    if len(text) <= MAX_LINE_CHARS:
        return text
    return f"{text[:MAX_LINE_CHARS]} [... {len(text) - MAX_LINE_CHARS} more characters]"


def numbered(hits):
    return "\n".join(f"{n:5}  {clip(text)}" for n, text in hits)


def render(brief_name, when, commands, excerpts, tests, missing, skipped, dropped, max_bytes):
    parts = [f"{MARKER}\n"
             f"This file was built by a script from `{brief_name}`: the code and tests that brief names, "
             "with line numbers.\n"
             f"A copy made at {when}; the files themselves are the truth. Open a file only for what this lacks.\n"
             + (SHELL_LINE if on_windows() else "")]
    if commands:
        parts.append("## How to run\n" + block("\n".join(commands)))
    if excerpts:
        parts.append("## The code the brief names\n")
        parts.extend(f"### {head}\n" + (block(numbered(hits)) if hits else "")
                     for _, _, shown in excerpts for head, hits in shown)
    if tests:
        parts.append("## Tests that already touch it\n")
        parts.extend(f"### {head}\n" + block(numbered(hits)) for _, _, shown in tests for head, hits in shown)
    if missing:
        parts.append("## Not found\n" + "".join(f"- `{w}`: {r}\n" for w, r in missing.items()))
    if skipped or dropped:
        parts.append("## Not included\n" + "".join(f"- `{w}`: {r}\n" for w, r in skipped.items())
                     + "".join(f"- {d}: dropped for size (--max-bytes {max_bytes})\n" for d in dropped))
    return "\n".join(parts)


def is_packet(path, marker=MARKER):
    """True when the file's first line is the marker line (this script's, or the one a sibling script passes)."""
    with open(path, "rb") as f:
        first = f.readline(len(marker) * 4)
    return first.rstrip(b"\r\n") == marker.encode("utf-8")


def make_packet(index, item, clock):
    """Build and write one packet; every failure becomes a row with ok false and a plain error."""
    brief = Path(item["brief"])
    out = Path(item["out"]) if item.get("out") else brief.parent / "PREFETCH.md"
    row = {"index": index, "brief": str(brief), "out": str(out), "ok": False, "bytes": 0, "files": [], "tests": [],
           "dropped": [], "error": ""}
    try:
        if out.exists() and not (out.is_file() and is_packet(out)):
            raise ValueError(f"refusing to replace {out}: it is not a packet this script wrote")
        text, files, tests, dropped, warning, named = build(Path(item["root"]), brief, item["commands"], item["span"],
                                                     item["tests"], item["max_bytes"], clock)
        data = text.encode("utf-8")
        out.write_bytes(data)
    except (OSError, ValueError) as exc:
        row["error"] = str(exc)
        return row
    row.update(ok=True, bytes=len(data), files=files, tests=tests, dropped=dropped)
    if warning:
        row["warning"] = warning
    note = size_note(*named)
    if note:
        row["note"] = note
    return row


ITEM_TYPES = {"root": str, "brief": str, "out": str, "commands": list, "span": int, "max_bytes": int, "tests": list}


def read_list_file(path):
    """UTF-8 (with or without BOM) or UTF-16 with a BOM, as PowerShell 5's > writes."""
    text, bad = decode(path.read_bytes())
    if bad:
        raise ValueError(f"Cannot decode list file {path}. Save it as UTF-8, or as UTF-16 with a BOM.")
    return text


def list_items(text, defaults):
    """One JSON object a line; the command-line options fill in what a line leaves out."""
    items = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"list file line {number} is not JSON: {exc}") from None
        if not isinstance(item, dict):
            raise ValueError(f"list file line {number} is not a JSON object.")
        for key, value in item.items():
            kind = ITEM_TYPES.get(key)
            if kind is None:
                raise ValueError(f"list file line {number}: unknown key {key!r}; use " + ", ".join(ITEM_TYPES) + ".")
            if (not isinstance(value, kind) or isinstance(value, bool)
                    or (kind is list and not all(isinstance(v, str) for v in value))):
                raise ValueError(f"list file line {number}: {key} must be "
                                 + {str: "a string", int: "a whole number", list: "a list of strings"}[kind] + ".")
        for key in ("root", "brief"):
            if not item.get(key):
                raise ValueError(f"list file line {number} needs {key!r}.")
        items.append({**defaults, **item})
    return items


def check_item(item):
    if item["span"] < 1:
        raise ValueError("span must be 1 or greater.")
    if item["max_bytes"] < 1:
        raise ValueError("max_bytes must be 1 or greater.")
    return item


def main(argv=None, clock=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", help="The folder the brief's paths belong to. Nothing outside it is read.")
    parser.add_argument("--brief", help="A text or Markdown file that names files as path or path:line.")
    parser.add_argument("--out", help="Where to write the packet (default PREFETCH.md beside the brief).")
    parser.add_argument("--command", action="append", default=[], dest="commands", metavar="CMD",
                        help="A command for the packet's 'How to run' section, verbatim. Repeat for more.")
    parser.add_argument("--span", type=int, default=30, help="Lines shown either side of a named line (default 30).")
    parser.add_argument("--max-bytes", type=int, default=24000, help="The packet's size limit (default 24000).")
    parser.add_argument("--tests", action="append", metavar="GLOB",
                        help="Where tests live, relative to the root. Repeat for more. Default: "
                             + ", ".join(DEFAULT_TESTS) + ".")
    parser.add_argument("--list-file", type=Path,
                        help="One JSON object a line: root and brief, and optionally out, commands, span, max_bytes, "
                             "tests. The options above fill in what a line leaves out.")
    parser.add_argument("--jsonl", action="store_true",
                        help="Print each row as a JSON line (with 'index') as soon as it finishes.")
    args = parser.parse_intermixed_args(argv)
    defaults = {"out": args.out, "commands": args.commands, "span": args.span, "max_bytes": args.max_bytes,
                "tests": args.tests or list(DEFAULT_TESTS)}
    try:
        if args.list_file:
            if args.root or args.brief or args.out:
                raise ValueError("--list-file cannot be combined with --root, --brief or --out: "
                                 "put each item on its own line.")
            items = list_items(read_list_file(args.list_file), {**defaults, "out": ""})
        elif args.root and args.brief:
            items = [{"root": args.root, "brief": args.brief, **defaults}]
        elif args.root or args.brief:
            raise ValueError("--root and --brief go together.")
        else:
            items = []
        items = [check_item(item) for item in items]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not items:
        parser.error("Give --root and --brief, or a --list-file with at least one item.")
    clock = clock or (lambda: datetime.now(timezone.utc))
    rows = []
    for i, item in enumerate(items):
        rows.append(make_packet(i, item, clock))
        if args.jsonl:
            print(json.dumps(rows[-1]), flush=True)
    if not args.jsonl:
        print(json.dumps(rows))
    return 0 if all(row["ok"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
