"""Bridge : how an agent reaches a live directory and checks one thing exactly.

Standard library only. It reads LIVE.json in the index folder to find the holder, and asks it. Nothing here opens
the project: the holder answers from memory, after checking the one file concerned is still the file it indexed.

  bridge.py INDEX status
  bridge.py INDEX confirm PATH LINE "quoted text"     is this text really at this place? yes or no, with the lines
  bridge.py INDEX lines PATH FIRST LAST               the exact lines
  bridge.py INDEX find "exact text" [--limit 20]      every place it appears; identical copies are counted once
  bridge.py INDEX ask "plain words" [--max-bytes 24000] [--out FILE]     a packet of the most relevant code
  bridge.py INDEX copies PATH                         where else the identical file exists
  bridge.py INDEX refresh                             fold in what changed on disk, now

INDEX can be left out when the PREFETCH_LIVE variable names it. Paths are relative to the live directory, with
forward slashes. Exit 0 with an answer, 3 when the directory is not live, 4 when the holder refused.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def call(index, path, payload):
    note = Path(index) / "LIVE.json"
    if not note.is_file():
        print(json.dumps({"live": False, "note": f"no LIVE.json in {index}: the holder is not running"}))
        sys.exit(3)
    n = json.loads(note.read_text(encoding="utf-8"))
    req = urllib.request.Request(f"http://127.0.0.1:{n['port']}{path}", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-Token": n["token"]})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        print(exc.read().decode("utf-8", "replace"))
        sys.exit(4)
    except (urllib.error.URLError, OSError) as exc:
        print(json.dumps({"live": False, "note": f"LIVE.json is there but the holder does not answer: {exc}"}))
        sys.exit(3)


def utf8_out():
    # Run with -I, Python ignores PYTHONUTF8, so on Windows a pipe gets cp1252 and an arrow in a held line
    # raised UnicodeEncodeError (a ValueError), which read as bad usage. Write UTF-8, and never crash on a character.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv):
    utf8_out()
    args = list(argv)
    verbs = ("status", "confirm", "lines", "find", "ask", "copies", "refresh", "stop")
    index = os.environ.get("PREFETCH_LIVE") if args and args[0] in verbs else (args.pop(0) if args else None)
    if not index or not args or args[0] not in verbs:
        print(__doc__)
        return 2
    verb, rest = args[0], args[1:]
    opt = {}
    while "--limit" in rest or "--max-bytes" in rest or "--out" in rest:
        for flag in ("--limit", "--max-bytes", "--out"):
            if flag in rest:
                i = rest.index(flag)
                if i + 1 >= len(rest):
                    print(f"{flag} needs a value\n\n{__doc__}")
                    return 2
                opt[flag] = rest[i + 1]
                del rest[i:i + 2]
    try:
        if verb == "confirm":
            out = call(index, "/confirm", {"path": rest[0], "line": int(rest[1]), "quote": rest[2]})
            print(("CONFIRMED" if out.get("confirmed") else "NOT CONFIRMED") + (" on that exact line" if out.get("on_that_exact_line") else "")
                  + f": {out.get('note', '')}")
            for n, s in out.get("lines", []):
                print(f"{n:5}  {s}")
            return 0
        if verb == "lines":
            out = call(index, "/lines", {"path": rest[0], "first": int(rest[1]), "last": int(rest[2])})
            print(f"{rest[0]}: {out.get('note', '')}")
            for n, s in out.get("lines", []):
                print(f"{n:5}  {s}")
            return 0
        if verb == "find":
            out = call(index, "/find", {"text": rest[0], "limit": int(opt.get("--limit", 20))})
            print(f"{out['places_in_all']} places in all; showing {len(out['shown'])} distinct")
            for h in out["shown"]:
                print(f"{h['path']}:{h['line']}  {h['text']}" + (f"   ({h['identical_places']} identical places)" if h["identical_places"] > 1 else ""))
            return 0
        if verb == "ask":
            out = call(index, "/ask", {"report": rest[0], "max_bytes": int(opt.get("--max-bytes", 24000))})
            if "--out" in opt:
                Path(opt["--out"]).write_text(out["packet"], encoding="utf-8", newline="\n")
                print(json.dumps({k: v for k, v in out.items() if k != "packet"}))
            else:
                print(out["packet"])
            return 0
        if verb == "copies":
            print(json.dumps(call(index, "/copies", {"path": rest[0]}), indent=1))
            return 0
        print(json.dumps(call(index, "/" + verb, {}), indent=1))
        return 0
    except (IndexError, ValueError):
        print(__doc__)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
