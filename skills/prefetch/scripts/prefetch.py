"""Read a batch of relative GitHub REST endpoints through the existing gh login."""
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

REFUSED = "Supply a relative REST endpoint on the current GitHub host."
RATE_LIMITED = re.compile(r"HTTP 429|rate limit", re.IGNORECASE)
RETRY_AFTER = re.compile(r"retry[- ]after\W{0,3}(\d+)", re.IGNORECASE)
DEADLINE_ERROR = "not finished before --deadline"
CALL_TIMEOUT = 90
MAX_RETRY_WAIT = 60


def endpoint(value):
    if not value or not value.isprintable() or any(c.isspace() for c in value):
        raise ValueError("Each REST endpoint must be a single path with URL-encoded spaces.")
    if value.startswith("//") or "\\" in value or "#" in value:
        raise ValueError(REFUSED)
    value = value.removeprefix("/")
    parsed = urlsplit(value)
    path = parsed.path
    for _ in range(10):  # decode until stable, so %2e%2e and %252e%252e are both seen as ..
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    else:
        raise ValueError(REFUSED)
    if (parsed.scheme or parsed.netloc or not re.match(r"[a-zA-Z0-9]", path) or "\\" in path
            or ".." in path.split("/") or path.rstrip("/").lower() == "graphql"):
        raise ValueError(REFUSED)
    return value


def parse_pages(raw):
    """gh api --paginate prints one JSON document per page; join list pages into one list."""
    decoder = json.JSONDecoder()
    docs, pos = [], 0
    while True:
        while pos < len(raw) and raw[pos].isspace():
            pos += 1
        if pos >= len(raw):
            break
        doc, pos = decoder.raw_decode(raw, pos)
        docs.append(doc)
    if not docs:
        return None
    if len(docs) == 1:
        return docs[0]
    if all(isinstance(d, list) for d in docs):
        return [item for d in docs for item in d]
    return docs


def failure(run):
    code = run.returncode
    error = run.stderr.decode("utf-8", errors="replace").strip()
    if code < 0:  # killed by a signal: report it the way a shell does (128 + signal)
        try:
            name = signal.Signals(-code).name
        except ValueError:
            name = f"signal {-code}"
        code = 128 - code
        error = f"GitHub CLI was killed by {name}." + (f" {error}" if error else "")
    return code, error or f"GitHub CLI exited with {code}."


def read_one(gh, path, jq, first_line=False, max_bytes=0, paginate=False, deadline_at=None):
    command = [gh, "api", "--method", "GET"]
    if paginate:
        command.append("--paginate")
    if jq is not None:
        command.extend(("--jq", jq))
    command.extend(("--", path))
    row = {"path": path, "ok": False, "exit": 1, "data": None}
    waited = 0
    for attempt in range(4):
        limit = CALL_TIMEOUT
        if deadline_at is not None:
            remaining = deadline_at - time.monotonic()
            if remaining <= 0:
                row.update(exit=124, error=DEADLINE_ERROR)
                return row
            limit = min(CALL_TIMEOUT, remaining)
        try:
            run = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=limit)
        except subprocess.TimeoutExpired:
            row.update(exit=124, error=DEADLINE_ERROR if limit < CALL_TIMEOUT
                       else f"GitHub CLI timed out after {CALL_TIMEOUT} seconds.")
            return row
        except OSError as exc:
            row["error"] = str(exc)
            return row
        if run.returncode:
            code, error = failure(run)
            if attempt < 3 and run.returncode > 0 and RATE_LIMITED.search(error):
                found = RETRY_AFTER.search(error)
                delay = min(int(found.group(1)) if found else 2 ** (attempt + 1), MAX_RETRY_WAIT - waited)
                if deadline_at is not None:
                    delay = min(delay, deadline_at - time.monotonic())
                if delay > 0:
                    waited += delay
                    time.sleep(delay)
                    continue
            row.update(exit=code, error=error)
            return row
        if max_bytes and len(run.stdout) > max_bytes:
            row.update(bytes=len(run.stdout),
                       error=f"response of {len(run.stdout)} bytes exceeds --max-bytes {max_bytes}")
            return row
        try:
            raw = run.stdout.decode("utf-8")
        except UnicodeDecodeError:
            raw = run.stdout.decode("utf-8", errors="replace")
            row["warning"] = "GitHub CLI output contained invalid UTF-8; bytes were replaced."
        if raw.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            row.update(error="GitHub CLI returned an HTML page instead of an API response.")
            return row
        try:
            if jq is not None:
                data = raw.partition("\n")[0].rstrip("\r") if first_line else raw.rstrip("\r\n")
            elif paginate:
                data = parse_pages(raw)
            else:
                data = json.loads(raw) if raw.strip() else None
        except ValueError as exc:
            row.update(error=f"GitHub CLI output is not JSON: {exc}")
            return row
        if not raw.strip():
            row["note"] = ("--jq produced no output: the filter may not fit this reply" if jq is not None
                           else "empty response")
        row.update(ok=True, exit=0, data=data)
        return row
    return row


def find_gh(environ=None):
    """The GitHub CLI from an absolute PATH entry only.

    shutil.which also looks in the current folder on Windows (unless
    NoDefaultCurrentDirectoryInExePath is set), so a gh.exe inside a cloned
    repository would run with the user's GitHub login.
    """
    environ = os.environ if environ is None else environ
    name = "gh.exe" if os.name == "nt" else "gh"
    for folder in environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not os.path.isabs(folder):
            continue
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return candidate
    return None


def list_entries(text):
    """One endpoint per line, optionally followed by a tab and a --jq filter for that endpoint only."""
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        path, tab, jq = line.partition("\t")
        entries.append((path.strip(), jq.strip() if tab and jq.strip() else None))
    return entries


def read_list_file(path):
    """UTF-8 (with or without BOM) or UTF-16 with a BOM, as PowerShell 5's > writes."""
    data = path.read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        raise ValueError(f"Cannot decode list file {path} as {encoding}. "
                         "Save it as UTF-8, or as UTF-16 with a BOM.") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--list-file", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=8, metavar="1..16")
    parser.add_argument("--jq", help="Project each response using gh's jq filter.")
    parser.add_argument("--first-line", action="store_true", help="Keep the first line of each --jq text result.")
    parser.add_argument("--paginate", action="store_true", help="Fetch every page of list endpoints (gh api --paginate).")
    parser.add_argument("--max-bytes", type=int, default=1000000,
                        help="Fail a response larger than this many bytes (default 1000000; 0 means no cap).")
    parser.add_argument("--deadline", type=float, default=300, metavar="SECONDS",
                        help="Overall time limit (default 300); unfinished requests become exit 124 rows.")
    parser.add_argument("--jsonl", action="store_true",
                        help="Print each row as a JSON line (with 'index') as soon as it finishes.")
    args = parser.parse_intermixed_args(argv)
    if args.first_line and args.paginate:
        parser.error("--first-line cannot be combined with --paginate: it would keep only the first line "
                     "of all pages together. Use --jq with --paginate and take the lines you need.")
    if args.max_bytes < 0:
        parser.error("--max-bytes must be 0 or greater.")
    if not args.deadline > 0:
        parser.error("--deadline must be greater than 0.")
    entries = [(path, args.jq) for path in args.paths]
    try:
        if args.list_file:
            entries.extend((path, jq if jq is not None else args.jq)
                           for path, jq in list_entries(read_list_file(args.list_file)))
        entries = [(endpoint(path), jq) for path, jq in entries]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not entries:
        parser.error("Name at least one REST endpoint.")
    if args.first_line and any(jq is None for _, jq in entries):
        parser.error("--first-line requires a --jq filter for every endpoint.")
    paths = [path for path, _ in entries]
    gh = find_gh()
    if not gh:
        parser.error("GitHub CLI (gh) is unavailable in this task.")
    deadline_at = time.monotonic() + args.deadline
    rows = [None] * len(paths)

    def emit(i, row):
        rows[i] = row
        if args.jsonl:
            print(json.dumps({"index": i, **row}, allow_nan=False), flush=True)

    pool = ThreadPoolExecutor(max_workers=min(args.jobs, len(paths)))
    try:
        futures = [pool.submit(read_one, gh, path, jq, args.first_line, args.max_bytes,
                               args.paginate, deadline_at) for path, jq in entries]
        index = {future: i for i, future in enumerate(futures)}
        try:
            for future in as_completed(futures, timeout=max(0, deadline_at - time.monotonic())):
                emit(index[future], future.result())
        except FuturesTimeout:
            pass
        for i, row in enumerate(list(rows)):
            if row is None:
                emit(i, {"path": paths[i], "ok": False, "exit": 124, "data": None, "error": DEADLINE_ERROR})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not args.jsonl:
        print(json.dumps(rows, allow_nan=False))
    return 0 if all(row["ok"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
