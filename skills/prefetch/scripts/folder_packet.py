#!/usr/bin/env python3
"""Build a folder packet: one text file that lets an agent with no tools read a whole folder.

For each folder it writes `<out-dir>/<folder name>.md`: the size of the folder, a tree two levels deep with
file counts and megabytes, the file types, and then the start of its text files, notes and results first and
shallow before deep, until the size limit is reached. The packet says how many files it showed and how many
it cut, so the reader can say what it did not see.

It reads only inside the folder, never follows a link or junction, never opens a file that looks like a secret
(the same name rules as packet.py), and skips package and cache folders. Same folder, same packet.

Usage: folder_packet.py --out-dir packets FOLDER [FOLDER ...] [--max-bytes 300000] [--head 2500] [--jsonl]
Prints one JSON row per folder, in input order: index, folder, out, ok, files, megabytes, text_files, shown,
secrets_skipped, bytes, error. Exit 0 when every folder is ok, 1 when one failed, 2 when the input is refused.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packet  # noqa: E402

MARKER = "# Folder packet (built by prefetch folder_packet.py)"
DEFAULT_MAX_BYTES = 300_000   # about 120,000 tokens: fits a 200,000-token model with room for the answer
DEFAULT_HEAD = 2_500          # bytes shown from the start of each file
MAX_TREE_ROWS = 400
FIRST = (".md", ".markdown", ".txt", ".rst", ".tsv", ".csv")   # notes and results: shown before code
LOGS = (".log", ".out", ".err")                                  # run output: shown last, so it is cut first
TEXT = frozenset("." + e for e in packet.KNOWN_EXT - {"pem", "key", "pfx", "token", "env", "lock", "ipynb"}) | set(LOGS)


def scan(root):
    """Walk the folder once. Returns (text files as (relative posix path, size), per-part file counts,
    per-part bytes, file types, how many secret-looking files and folders were skipped)."""
    texts, count, size, kinds, secrets = [], Counter(), Counter(), Counter(), 0
    for here, dirs, files in os.walk(root):
        secrets += sum(1 for d in dirs if d.lower() in packet.SECRET_FOLDERS)
        dirs[:] = sorted(d for d in dirs if d.lower() not in packet.SECRET_FOLDERS and d not in packet.SKIP_FOLDERS
                         and not os.path.islink(os.path.join(here, d)) and not is_junction(os.path.join(here, d)))
        rel = Path(here).relative_to(root).parts
        part = "/".join(rel[:2]) or "."
        for name in sorted(files):
            full = os.path.join(here, name)
            if os.path.islink(full):
                continue
            try:
                n = os.path.getsize(full)
            except OSError:
                continue
            count[part] += 1
            size[part] += n
            kinds[os.path.splitext(name)[1].lower() or "(none)"] += 1
            if packet.looks_secret(name):
                secrets += 1
            elif os.path.splitext(name)[1].lower() in TEXT and 0 < n:
                texts.append(("/".join(rel + (name,)), n))
    return texts, count, size, kinds, secrets


def is_junction(path):
    check = getattr(os.path, "isjunction", None)   # Python 3.12 and later
    return bool(check and check(path))


def order(texts):
    """Notes and results, then code, then run output; shallow before deep, then by name. So the limit cuts
    bulk, not findings."""
    def rank(name):
        return 0 if name.endswith(FIRST) else 2 if name.endswith(LOGS) else 1
    return sorted(texts, key=lambda t: (rank(t[0].lower()), t[0].count("/"), t[0].lower()))


def head_of(path, head):
    """The start of a file as text, or None for a binary file."""
    with open(path, "rb") as f:
        data = f.read(head)
    if b"\x00" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    while data and (data[-1] & 0xC0) == 0x80:   # do not end in the middle of a UTF-8 character
        data = data[:-1]
    if data and data[-1] >= 0xC0:
        data = data[:-1]
    text, _ = packet.decode(data)
    return "\n".join(packet.clip(line) for line in text.splitlines())


def build(root, max_bytes, head):
    root = Path(root)
    texts, count, size, kinds, secrets = scan(root)
    total, mb = sum(count.values()), sum(size.values()) / 1e6
    parts = sorted(count)
    lines = [MARKER, f"Folder: {root.as_posix()}",
             f"{total:,} files, {mb:,.1f} MB. Package and cache folders are left out of the count. "
             f"Not opened because the name looks like a secret: {secrets}.",
             f"A script built this packet. A file over {head:,} bytes is shown from its start only; each heading says which.", "",
             "## Tree (two levels): files, MB"]
    lines += [f"- {p}: {count[p]:,} files, {size[p] / 1e6:,.1f} MB" for p in parts[:MAX_TREE_ROWS]]
    if len(parts) > MAX_TREE_ROWS:
        lines.append(f"- (and {len(parts) - MAX_TREE_ROWS:,} more parts, not listed)")
    lines += ["", "## File types", ", ".join(f"{k} {n:,}" for k, n in kinds.most_common(15)) or "(no files)", "",
              "## Contents", ""]
    text = "\n".join(lines)
    cut = "\n(Shown: the start of {:,} of {:,} text files. The rest were cut by the size limit.)\n"
    room = max_bytes - len(text.encode("utf-8")) - len(cut.format(len(texts), len(texts)).encode("utf-8"))
    blocks, shown = [], 0
    for rel, n in order(texts):
        try:
            body = head_of(root / rel, head)
        except OSError:
            continue
        if body is None:
            continue
        how = "whole" if n <= head else f"first {head:,} shown"
        block = f"### {rel} ({n:,} bytes, {how})\n{body}\n\n"
        cost = len(block.encode("utf-8"))
        if cost > room:
            break
        blocks.append(block)
        room -= cost
        shown += 1
    all_shown = f"\n(Shown: all {shown:,} text files.)\n"
    text += "".join(blocks) + (all_shown if shown == len(texts) else cut.format(shown, len(texts)))
    facts = {"files": total, "megabytes": round(mb, 1), "text_files": len(texts), "shown": shown, "secrets_skipped": secrets}
    note = packet.size_note(sum(n for _, n in texts), len(texts))   # the folder's text, not the capped packet
    return text, facts | ({"note": note} if note else {})


def make(index, folder, out, max_bytes, head):
    row = {"index": index, "folder": str(folder), "out": str(out), "ok": False}
    if not Path(folder).is_dir():
        return row | {"error": "not a folder"}
    if out.exists() and not packet.is_packet(out, MARKER):
        return row | {"error": "the output file exists and is not a folder packet; not replaced"}
    try:
        text, facts = build(folder, max_bytes, head)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        return row | {"error": str(exc)}
    note = facts.pop("note", None)
    return row | facts | {"ok": True, "bytes": len(text.encode("utf-8"))} | ({"note": note} if note else {})


def out_names(folders):
    """One packet name per folder; folders that share a name get their parent's name in front."""
    names = [Path(f).resolve().name or "root" for f in folders]
    return [(n if names.count(n) == 1 else f"{Path(f).resolve().parent.name}-{n}") + ".md" for f, n in zip(folders, names)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a folder packet for an agent that has no tools.")
    ap.add_argument("folders", nargs="+", help="The folders to pack, one packet each.")
    ap.add_argument("--out-dir", required=True, help="Where the packets go: <out-dir>/<folder name>.md")
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, help=f"A packet's size limit (default {DEFAULT_MAX_BYTES:,}).")
    ap.add_argument("--head", type=int, default=DEFAULT_HEAD, help=f"Bytes shown from the start of each file (default {DEFAULT_HEAD:,}).")
    ap.add_argument("--jsonl", action="store_true", help="Print each row as a JSON line as soon as it finishes.")
    a = ap.parse_args(argv)
    if a.max_bytes < 2000 or a.head < 100:
        ap.error("--max-bytes takes at least 2000 and --head at least 100")
    rows = []
    for i, (folder, name) in enumerate(zip(a.folders, out_names(a.folders))):
        row = make(i, folder, Path(a.out_dir) / name, a.max_bytes, a.head)
        rows.append(row)
        if a.jsonl:
            print(json.dumps(row), flush=True)
    if not a.jsonl:
        print(json.dumps(rows, indent=1))
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
