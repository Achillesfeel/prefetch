"""Lane : hold a big run's folder open, and close it with one short page.

The chat that conducts a run opens a lane when it decides to, before the run. The agents inside the run never use
it. A second chat, on another login on the same computer, can enter the lane to confirm findings and compare.

  lane.py open ROOT LANE [--model DIR] [--every 60] [--note "what the run is"]
  lane.py changed LANE
  lane.py check LANE FINDINGS [--out FILE]
  lane.py compare FILE_A FILE_B
  lane.py close LANE [--page FILE]
  lane.py status LANE

open     counts ROOT into LANE/count-open (how things were; nothing is opened), builds the index in LANE/index and
         starts `holder.py keep` on it, detached, then writes LANE/LANE.json. Without the model or its packages the
         lane is still opened, by the count alone ("held": false).
changed  every file added, changed (size or time) and deleted since open, of any kind. LANE is left out.
check    FINDINGS has one finding a line: path, line, quoted words, separated by tabs. Each is confirmed through the
         holder when it is live (the call `bridge.py confirm` makes), else from the file on disk.
compare  two check outputs, or two findings files: which rows agree, which differ, which only one has.
close    runs changed, writes the closing page (default LANE/CLOSE.md), stops the holder, sets the state "closed".
         Close never deletes or moves anything in ROOT.
status   open or closed, held or not, since when, and the holder's own status when it is live.

Examples:
  python lane.py open "C:/work/project" "C:/lanes/run-12" --note "fix the parser, 40 agents"
  python lane.py changed "C:/lanes/run-12"
  python lane.py check "C:/lanes/run-12" findings.tsv --out checked-b.tsv
  python lane.py compare checked-a.tsv checked-b.tsv
  python lane.py close "C:/lanes/run-12"

Every command prints one JSON object. Exit codes: 0 done; 2 bad usage; 3 the lane is in the wrong state (open on an
open lane, close on a closed one); 4 not a lane; 5 check: at least one finding not confirmed; 6 compare: the two
differ; 7 a step failed. Standard library only: the other scripts are started as processes.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
EXIT_OK, EXIT_USAGE, EXIT_STATE, EXIT_NO_LANE, EXIT_NOT_CONFIRMED, EXIT_DIFFER, EXIT_FAILED = 0, 2, 3, 4, 5, 6, 7
PAGE_LIST = 200          # each list on the closing page is cut here, with a count of the rest
LIVE_WAIT = 300          # seconds open waits for the holder's LIVE.json
STOP_WAIT = 60           # seconds close waits for LIVE.json to go
MARGIN = 3               # lines either side a quote may sit on, as the holder's confirm allows


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def say(obj, code=EXIT_OK):
    print(json.dumps(obj, indent=1, ensure_ascii=False))
    return code


def child_env():
    return {**os.environ, "PYTHONUTF8": "1"}


# ---- the lane's own notes -----------------------------------------------------------------------------------------

def read_lane(lane):
    p = Path(lane) / "LANE.json"
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def write_lane(lane, info):
    p = Path(lane) / "LANE.json"
    tmp = p.with_name("LANE.json.tmp")
    tmp.write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def live_note(lane):
    return Path(lane) / "index" / "LIVE.json"


def ask_holder(lane, path, payload):
    """The bridge's own call, made in this process. None when the holder is not live or refused."""
    if not live_note(lane).is_file():
        return None
    sys.path.insert(0, str(HERE))
    import bridge                                     # standard library only, like this file
    try:
        with contextlib.redirect_stdout(io.StringIO()):     # the bridge prints its own notes; this command prints one object
            return bridge.call(str(Path(lane) / "index"), path, payload)
    except SystemExit:
        return None


# ---- counting -----------------------------------------------------------------------------------------------------

def lane_prefix(root, lane):
    """LANE's path relative to ROOT with forward slashes, or None when it is outside ROOT."""
    try:
        rel = Path(lane).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    return rel if rel != "." else ""


def in_lane(rel, prefix):
    if prefix is None:
        return False
    a, b = (rel.lower(), prefix.lower()) if os.name == "nt" else (rel, prefix)
    return b == "" or a == b or a.startswith(b + "/")


def walk(root):
    """Every file under root: {relative path: (size, modified time in ns)}. Opens nothing, follows no link,
    the same rules as count.py's walk."""
    out, stack = {}, [""]
    while stack:
        rel = stack.pop()
        try:
            entries = list(os.scandir(os.path.join(root, rel)))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    continue
                r = f"{rel}/{e.name}" if rel else e.name
                if e.is_dir(follow_symlinks=False):
                    stack.append(r)
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    out[r] = (st.st_size, st.st_mtime_ns)
            except OSError:
                continue
    return out


def load_snapshot(lane):
    files = {}
    for line in (Path(lane) / "count-open" / "files.tsv").read_text(encoding="utf-8").splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4:
            files[parts[3]] = (int(parts[0]), int(parts[1]))
    return files


def drop_lane_rows(folder, prefix):
    """count.py counts the whole root; when LANE sits inside it, take LANE's own files back out."""
    if prefix is None:
        return
    for name in ("files.tsv", "hashes.tsv"):
        p = Path(folder) / name
        if p.is_file():
            keep = [line for line in p.read_text(encoding="utf-8").splitlines(True) if not in_lane(line.rstrip("\n").split("\t")[-1], prefix)]
            p.write_text("".join(keep), encoding="utf-8", newline="\n")


# ---- open ---------------------------------------------------------------------------------------------------------

def missing(model):
    """What the holder lacks on this machine (meaning_packet.missing_parts), and the model folder it would use."""
    sys.path.insert(0, str(HERE))
    import meaning_packet as mp                       # its import needs nothing outside the standard library
    return mp.missing_parts(model), str(mp.model_dir(model)[0])


def start_holder(root, lane, model, every):
    """Start `holder.py keep` detached, so it outlives this command. Returns (pid, None) once LIVE.json is there,
    or (None, why)."""
    log = open(Path(lane) / "holder.log", "a", encoding="utf-8")
    cmd = [sys.executable, "-u", "-B", str(HERE / "holder.py"), "keep", str(root), str(Path(lane) / "index"),
           "--model", model, "--count", str(Path(lane) / "count-open"), "--every", str(every)]
    kw = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT, "env": child_env(), "close_fds": True}
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kw)     # CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            proc = subprocess.Popen(cmd, creationflags=flags, **kw)               # the job does not allow breakaway
    else:
        proc = subprocess.Popen(cmd, start_new_session=True, **kw)
    log.close()
    end = time.monotonic() + LIVE_WAIT
    while time.monotonic() < end:
        if live_note(lane).is_file():
            return proc.pid, None
        if proc.poll() is not None:
            return None, f"holder.py keep ended with code {proc.returncode}; see holder.log in the lane"
        time.sleep(0.5)
    proc.kill()
    return None, f"no LIVE.json after {LIVE_WAIT} s; the holder was stopped; see holder.log in the lane"


def cmd_open(a):
    root, lane = Path(a.root), Path(a.lane)
    if not root.is_dir():
        return say({"error": f"ROOT is not a folder: {root}"}, EXIT_USAGE)
    old = read_lane(lane)
    if old and old.get("state") == "open":
        return say({"error": f"this lane is already open (since {old.get('opened')}); close it first", "lane": str(lane)}, EXIT_STATE)
    lane.mkdir(parents=True, exist_ok=True)
    prefix = lane_prefix(root, lane)
    t = time.perf_counter()
    r = subprocess.run([sys.executable, "-B", str(HERE / "count.py"), "build", str(root), str(lane / "count-open"), "--seconds", "60"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=child_env(), stdin=subprocess.DEVNULL)
    (lane / "count.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    if r.returncode != 0 or not (lane / "count-open" / "files.tsv").is_file():
        return say({"error": f"count.py build failed with code {r.returncode}; see count.log in the lane"}, EXIT_FAILED)
    drop_lane_rows(lane / "count-open", prefix)
    counted = len(load_snapshot(lane))
    info = {"root": str(root.resolve()), "lane": str(lane.resolve()), "opened": now(), "note": a.note or "", "state": "open",
            "held": False, "why_not_held": None, "holder_pid": None, "model": None, "every": a.every, "files_at_open": counted,
            "count_seconds": round(time.perf_counter() - t, 1), "closed": None}
    if live_note(lane).is_file():
        info["why_not_held"] = "a LIVE.json from an earlier holder is still in LANE/index; stop it with bridge.py, then open again"
    else:
        lacking, model = missing(a.model)
        info["model"] = model
        if lacking:
            info["why_not_held"] = "missing: " + "; ".join(lacking) + ". The count and the closing page work without the holder."
        else:
            with open(lane / "index.log", "w", encoding="utf-8") as log:
                b = subprocess.run([sys.executable, "-B", str(HERE / "index.py"), "build", str(root), str(lane / "index"), "--model", model],
                                   stdout=log, stderr=subprocess.STDOUT, env=child_env(), stdin=subprocess.DEVNULL)
            if b.returncode != 0:
                info["why_not_held"] = f"index.py build failed with code {b.returncode}; see index.log in the lane"
            else:
                pid, why = start_holder(root, lane, model, a.every)
                info["held"], info["holder_pid"], info["why_not_held"] = pid is not None, pid, why
    write_lane(lane, info)
    sys.path.insert(0, str(HERE))
    import packet                                     # the size note; standard library only
    snap = load_snapshot(lane)
    size_note = packet.size_note(sum(s for s, _ in snap.values()), len(snap))
    return say(info | ({"size_note": size_note} if size_note else {}))


# ---- changed ------------------------------------------------------------------------------------------------------

def changes(lane, info):
    refresh = ask_holder(lane, "/refresh", {})
    root = info["root"]
    prefix = lane_prefix(root, lane)
    before = load_snapshot(lane)
    after = {r: v for r, v in walk(root).items() if not in_lane(r, prefix)}
    before = {r: v for r, v in before.items() if not in_lane(r, prefix)}
    added = sorted(r for r in after if r not in before)
    deleted = sorted(r for r in before if r not in after)
    changed = sorted(r for r in after if r in before and after[r] != before[r])
    return {"lane": str(Path(lane).resolve()), "root": root, "since": info.get("opened"), "holder_refresh": refresh,
            "counts": {"added": len(added), "changed": len(changed), "deleted": len(deleted)},
            "added": added, "changed": changed, "deleted": deleted}


def need_lane(lane):
    info = read_lane(lane)
    if info is None:
        say({"error": f"not a lane: no LANE.json in {lane}"})
    return info


def cmd_changed(a):
    info = need_lane(a.lane)
    if info is None:
        return EXIT_NO_LANE
    return say(changes(a.lane, info))


# ---- check and compare --------------------------------------------------------------------------------------------

def unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
    return s


def squash(s):
    return " ".join(s.split())


def safe_rel(rel):
    """A path the disk check may open: inside the root, no secret name or folder. Same refusals as the holder."""
    if not rel or rel.startswith("/") or ":" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    sys.path.insert(0, str(HERE))
    import packet                                     # the secret-name rules; standard library only
    return not (packet.secret_path(parts) or packet.looks_secret(parts[-1]))


def confirm_on_disk(root, rel, line, quote):
    if not safe_rel(rel):
        return {"confirmed": False, "on_that_exact_line": False, "note": "refused: outside the root, or a secret"}
    p = Path(root) / rel
    try:
        if not p.resolve().is_relative_to(Path(root).resolve()):
            return {"confirmed": False, "on_that_exact_line": False, "note": "refused: outside the root"}
        got = []
        with open(p, encoding="utf-8", errors="replace") as fh:
            for n, s in enumerate(fh, 1):
                if n > line + MARGIN:
                    break
                if n >= line - MARGIN:
                    got.append((n, s.rstrip("\r\n")))
    except OSError:
        return {"confirmed": False, "on_that_exact_line": False, "note": "the file is not on disk"}
    q = squash(quote)
    window = squash(" ".join(s for _, s in got))
    return {"confirmed": bool(q) and q in window, "on_that_exact_line": bool(q) and any(n == line and q in squash(s) for n, s in got),
            "note": "read from disk"}


def read_findings(path):
    rows = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 3:
            raise ValueError(f"a finding needs path, line and quoted words, separated by tabs: {raw!r}")
        rows.append((parts[0].strip().replace("\\", "/"), int(parts[1]), unquote(parts[2])))
    return rows


def cmd_check(a):
    info = need_lane(a.lane)
    if info is None:
        return EXIT_NO_LANE
    try:
        findings = read_findings(a.findings)
    except (OSError, ValueError) as exc:
        return say({"error": str(exc)}, EXIT_USAGE)
    results = []
    for rel, line, quote in findings:
        out, how = ask_holder(a.lane, "/confirm", {"path": rel, "line": line, "quote": quote}), "holder"
        if out is None or (not out.get("confirmed") and out.get("found") is False):
            out, how = confirm_on_disk(info["root"], rel, line, quote), "disk"    # no holder, or a file it does not hold
        results.append({"path": rel, "line": line, "verdict": "CONFIRMED" if out.get("confirmed") else "NOT CONFIRMED",
                        "on_that_exact_line": bool(out.get("on_that_exact_line")), "quote": quote, "how": how, "note": out.get("note", "")})
    dest = Path(a.out) if a.out else Path(a.lane) / f"check-{time.strftime('%Y%m%d-%H%M%S')}.tsv"
    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# lane check: path, line, verdict, on that exact line, quoted words, how checked\n")
        for r in results:
            fh.write("\t".join([r["path"], str(r["line"]), r["verdict"], "yes" if r["on_that_exact_line"] else "no",
                                squash(r["quote"]), r["how"]]) + "\n")
    ok = sum(r["verdict"] == "CONFIRMED" for r in results)
    return say({"out": str(dest), "findings": len(results), "confirmed": ok, "not_confirmed": len(results) - ok, "results": results},
               EXIT_OK if ok == len(results) else EXIT_NOT_CONFIRMED)


def read_rows(path):
    """{(path, line): what was said}. A check row says its verdict; a findings row says its quoted words."""
    rows = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.startswith("#"):
            continue
        p = raw.split("\t")
        if len(p) < 3:
            raise ValueError(f"{path}: a row needs at least path, line and a third column: {raw!r}")
        key = (p[0].strip().replace("\\", "/"), int(p[1]))
        if p[2] in ("CONFIRMED", "NOT CONFIRMED"):
            rows[key] = f"{p[2]}, on that exact line: {p[3] if len(p) > 3 else '?'}"
        else:
            rows[key] = squash(unquote(p[2]))
    return rows


def cmd_compare(a):
    try:
        ra, rb = read_rows(a.file_a), read_rows(a.file_b)
    except (OSError, ValueError) as exc:
        return say({"error": str(exc)}, EXIT_USAGE)
    agree = [{"path": k[0], "line": k[1], "both": ra[k]} for k in sorted(ra) if k in rb and ra[k] == rb[k]]
    differ = [{"path": k[0], "line": k[1], "a": ra[k], "b": rb[k]} for k in sorted(ra) if k in rb and ra[k] != rb[k]]
    only_a = [{"path": k[0], "line": k[1], "a": ra[k]} for k in sorted(ra) if k not in rb]
    only_b = [{"path": k[0], "line": k[1], "b": rb[k]} for k in sorted(rb) if k not in ra]
    same = not (differ or only_a or only_b)
    return say({"agree_all": same, "counts": {"agree": len(agree), "differ": len(differ), "only_a": len(only_a), "only_b": len(only_b)},
                "differ": differ, "only_a": only_a, "only_b": only_b, "agree": agree}, EXIT_OK if same else EXIT_DIFFER)


# ---- close and status ---------------------------------------------------------------------------------------------

def verdicts(root, paths):
    out = []
    for rel in paths:
        if rel.rsplit("/", 1)[-1].upper() != "VERIFY-REPORT.MD":
            continue
        try:
            with open(Path(root) / rel, encoding="utf-8", errors="replace") as fh:
                first = next((s.strip() for s in fh if s.strip()), "(empty)")
        except OSError:
            first = "(could not be read)"
        out.append((rel, first))
    return out


def page_list(title, items):
    lines = [f"## {title} ({len(items)})", ""]
    lines += [f"- {r}" for r in items[:PAGE_LIST]] or ["- none"]
    if len(items) > PAGE_LIST:
        lines.append(f"- ... and {len(items) - PAGE_LIST} more (`lane.py changed` lists them all)")
    return lines + [""]


def cmd_close(a):
    info = need_lane(a.lane)
    if info is None:
        return EXIT_NO_LANE
    if info.get("state") != "open":
        return say({"error": f"this lane is not open (state {info.get('state')}, closed {info.get('closed')})"}, EXIT_STATE)
    ch = changes(a.lane, info)
    closed = now()
    found = verdicts(info["root"], ch["added"] + ch["changed"])
    page = [f"# Lane closed: {info.get('note') or '(no note)'}", "",
            f"- Root: {info['root']}", f"- Opened: {info.get('opened')}", f"- Closed: {closed}",
            f"- Held by the holder: {'yes' if info.get('held') else 'no, by the count alone'}",
            f"- Added {ch['counts']['added']}, changed {ch['counts']['changed']}, deleted {ch['counts']['deleted']}", "",
            "## Checkers' verdicts (first line of each VERIFY-REPORT.md added or changed)", ""]
    page += [f"- {rel}: {first}" for rel, first in found] or ["- none found", ""]
    if found:
        page.append("")
    page += page_list("Added", ch["added"]) + page_list("Changed", ch["changed"]) + page_list("Deleted", ch["deleted"])
    dest = Path(a.page) if a.page else Path(a.lane) / "CLOSE.md"
    dest.write_text("\n".join(page), encoding="utf-8", newline="\n")
    stopped, code = None, EXIT_OK
    if live_note(a.lane).is_file():
        ask_holder(a.lane, "/stop", {})
        end = time.monotonic() + STOP_WAIT
        while live_note(a.lane).is_file() and time.monotonic() < end:
            time.sleep(0.5)
        stopped = not live_note(a.lane).is_file()
        if not stopped:
            code = EXIT_FAILED
    info.update(state="closed", closed=closed, page=str(dest), holder_stopped=stopped)
    write_lane(a.lane, info)
    return say({"state": "closed", "page": str(dest), "closed": closed, "counts": ch["counts"], "verdicts": [{"path": r, "first_line": f} for r, f in found],
                "holder_stopped": stopped, **({"error": f"LIVE.json was still there after {STOP_WAIT} s"} if code else {})}, code)


def cmd_status(a):
    info = need_lane(a.lane)
    if info is None:
        return EXIT_NO_LANE
    holder = ask_holder(a.lane, "/status", {})
    return say({"state": info.get("state"), "held": info.get("held"), "live": holder is not None,
                "since": info.get("closed") if info.get("state") == "closed" else info.get("opened"), "opened": info.get("opened"),
                "closed": info.get("closed"), "note": info.get("note"), "root": info.get("root"), "why_not_held": info.get("why_not_held"),
                "holder": holder})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lane.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open", help="count ROOT, start the holder, write LANE.json")
    o.add_argument("root")
    o.add_argument("lane")
    o.add_argument("--model", help="the model folder for the holder (default: the one meaning_packet.py uses)")
    o.add_argument("--every", type=int, default=60, help="seconds between the holder's own refreshes")
    o.add_argument("--note", default="", help="what the run is, for the closing page")
    c = sub.add_parser("changed", help="files added, changed and deleted since open")
    c.add_argument("lane")
    k = sub.add_parser("check", help="confirm each finding: path, line, quoted words, separated by tabs")
    k.add_argument("lane")
    k.add_argument("findings")
    k.add_argument("--out")
    m = sub.add_parser("compare", help="two check outputs or two findings files")
    m.add_argument("file_a")
    m.add_argument("file_b")
    s = sub.add_parser("close", help="write the closing page, stop the holder, set the state closed")
    s.add_argument("lane")
    s.add_argument("--page")
    t = sub.add_parser("status", help="open or closed, held or not, since when")
    t.add_argument("lane")
    a = ap.parse_args(argv)
    return {"open": cmd_open, "changed": cmd_changed, "check": cmd_check, "compare": cmd_compare,
            "close": cmd_close, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
