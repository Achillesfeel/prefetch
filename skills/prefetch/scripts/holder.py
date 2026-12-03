"""Holder : keep a directory's index warm in RAM, fold changes in, and answer exact questions.

  holder.py start ROOT INDEX --model DIR [--count COUNT_INDEX] [--every 300] [--ram-mb 3000] [--port 0]

It loads the index from its SSD copy (never the project), then stays up. While it runs:
  - LIVE.json in INDEX is the notice: process, port, token, what is held, since when, and whether it is refreshing.
  - Every --every seconds, and when asked, it walks ROOT (nothing opened), re-reads only files whose size or
    modified time changed, embeds only chunks it has never seen, and writes them to the SSD copy as well.
  - Each answer about a file first checks that one file's size and time on disk. A changed file is re-read then
    and there, and the answer says so. So an answer is never older than the file.
It listens on this computer only, needs the token from LIVE.json, changes nothing in ROOT, and never loads a file
that looks like a secret. Use bridge.py to talk to it.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import count  # noqa: E402
import embed as gpu  # noqa: E402
import index as indexer  # noqa: E402
import meaning_packet as mp  # noqa: E402
import reservation  # noqa: E402
import save  # noqa: E402

CANDIDATES = 2000


def body_of(text):
    return text.split("\n", 1)[1] if "\n" in text else text


class Held:
    def __init__(self, root, index, model, count_index=None):
        t = time.perf_counter()
        self.root, self.dir = Path(root), Path(index)
        self.lock = threading.RLock()
        self.saver = save.Saver(self.dir, Path(model).name, json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))["max_tokens"])
        m = self.saver.manifest
        self.vec = np.vstack([np.load(self.dir / f"vectors-{n:05d}.npy") for n in m["shards"]]).astype(np.float32)
        self.hashes = [h for n in m["shards"] for h in (self.dir / f"hashes-{n:05d}.txt").read_text(encoding="ascii").split()]
        self.texts = [x for n in m["shards"] for x in json.loads((self.dir / f"texts-{n:05d}.json").read_text(encoding="utf-8"))]
        self.row = {h: i for i, h in enumerate(self.hashes)}
        self.files, self.where = {}, {}
        with open(self.dir / "files.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                self._set_file(r)
        self.copies = {}
        if count_index:
            files, hashes = count.load(count_index)
            groups = {}
            for rel, (size, mtime, h) in hashes.items():
                groups.setdefault(h, []).append(rel)
            self.copies = {rel: groups[h] for rel, (_, _, h) in hashes.items() if len(groups[h]) > 1}
        self.gpu = gpu.Gpu(model, max_tokens=m["max_tokens"], token_budget=4096)
        self.gpu.embed(["warm up"])
        self.load_seconds = time.perf_counter() - t
        self.asked, self.refreshing, self.last_refresh = 0, False, None

    def _set_file(self, r):
        old = self.files.get(r["p"])
        if old:
            for a, b, h in old["c"]:
                places = self.where.get(h)
                if places:
                    places[:] = [p for p in places if p[0] != r["p"]]
        self.files[r["p"]] = r
        for a, b, h in r["c"]:
            self.where.setdefault(h, []).append((r["p"], a, b))

    def ram_mb(self):
        return (self.vec.nbytes + sum(len(x) for x in self.texts)) / 1e6

    # ---- keeping current --------------------------------------------------------------------------------------

    def _reindex(self, rels):
        """Re-read these files, embed chunks never seen, update RAM and the SSD copy. Returns how many chunks were new."""
        new_h, new_t, records = [], [], []
        for rel in rels:
            p = self.root / rel
            try:
                st = p.stat()
                cs = indexer.file_chunks(mp.code_packet.decode(p.read_bytes())[0])
            except OSError:
                continue
            for a, b, body, h in cs:
                if h not in self.row and h not in new_h:
                    new_h.append(h)
                    new_t.append(f"{rel}\n{body}")
            records.append({"p": rel, "s": st.st_size, "m": st.st_mtime_ns, "c": [[c[0], c[1], c[3]] for c in cs]})
        if new_h:
            vec = self.gpu.embed(new_t)
            self.saver.add(new_h, vec, new_t)
            with self.lock:
                self.vec = np.vstack([self.vec, vec.astype(np.float32)])
                for h, x in zip(new_h, new_t):
                    self.row[h] = len(self.hashes)
                    self.hashes.append(h)
                    self.texts.append(x)
        with self.lock:
            for r in records:
                self._set_file(r)
        for r in records:
            self.saver.add_file(r)
        if self.saver.rows:
            self.saver._write(len(self.saver.rows))        # changes go to the SSD copy at once, not at the next full shard
        return len(new_h)

    def refresh(self):
        """Walk the tree (nothing opened), fold in what changed, drop what was deleted."""
        if self.refreshing:
            return {"already_refreshing": True}
        self.refreshing = True
        t = time.perf_counter()
        try:
            seen, changed = set(), []
            for rel, size, mtime, secret in count.walk(str(self.root)):
                if secret or Path(rel).suffix.lower() not in mp.CODE or size > mp.MAX_FILE_BYTES or size == 0:
                    continue
                if any(part in mp.folder_packet.packet.SKIP_FOLDERS for part in rel.split("/")[:-1]):
                    continue
                seen.add(rel)
                r = self.files.get(rel)
                if not r or (r["s"], r["m"]) != (size, mtime):
                    changed.append(rel)
            gone = [rel for rel in self.files if rel not in seen]
            with self.lock:
                for rel in gone:
                    r = self.files.pop(rel)
                    for a, b, h in r["c"]:
                        places = self.where.get(h)
                        if places:
                            places[:] = [p for p in places if p[0] != rel]
            new = self._reindex(changed) if changed else 0
            self.last_refresh = time.strftime("%Y-%m-%d %H:%M:%S")
            return {"changed_files": len(changed), "deleted_files": len(gone), "new_chunks": new, "seconds": round(time.perf_counter() - t, 1)}
        finally:
            self.refreshing = False

    def current(self, rel):
        """True when the file on disk is the one that was indexed. A changed file is re-read first."""
        r = self.files.get(rel)
        try:
            st = (self.root / rel).stat()
        except OSError:
            return False, "the file is not on disk"
        if r and (r["s"], r["m"]) == (st.st_size, st.st_mtime_ns):
            return True, "unchanged since it was indexed"
        self._reindex([rel])
        return True, "the file had changed; it was re-read just now"

    # ---- answers ----------------------------------------------------------------------------------------------

    def lines(self, rel, first, last):
        rel = rel.replace("\\", "/")
        ok, note = self.current(rel)
        r = self.files.get(rel)
        if not ok or not r:
            return {"found": False, "note": note if not ok else "not an indexed text file"}
        got = {}
        for a, b, h in r["c"]:
            if b < first or a > last:
                continue
            for k, s in enumerate(body_of(self.texts[self.row[h]]).splitlines()):
                if first <= a + k <= last:
                    got[a + k] = s
        return {"found": True, "path": rel, "note": note, "lines": [[n, got[n]] for n in sorted(got)]}

    def confirm(self, rel, line, quote, margin=3):
        """Is this text really at this place? The check an agent runs on one finding instead of trusting a summary."""
        out = self.lines(rel, max(1, line - margin), line + margin)
        if not out.get("found"):
            return {"confirmed": False, **out}
        squash = lambda s: " ".join(s.split())
        window = squash(" ".join(s for _, s in out["lines"]))
        exact = any(n == line and squash(quote) in squash(s) for n, s in out["lines"])
        return {"confirmed": squash(quote) in window, "on_that_exact_line": exact, **out}

    def find(self, needle, limit=20):
        hits, total, seen = [], 0, set()
        for i, x in enumerate(self.texts):
            body = body_of(x)
            pos = body.find(needle)
            if pos < 0:
                continue
            places = self.where.get(self.hashes[i]) or []
            if not places:
                continue
            rel, a, b = places[0]
            n = a + body.count("\n", 0, pos)
            if (rel, n) in seen:                 # the same line, met again in the overlapping next chunk
                continue
            seen.add((rel, n))
            total += len(places)
            if len(hits) < limit:
                hits.append({"path": rel, "line": n, "text": body.splitlines()[n - a][:240], "identical_places": len(places)})
        return {"places_in_all": total, "shown": hits}

    def ask(self, report, limit):
        t = time.perf_counter()
        q = self.gpu.embed([report])[0].astype(np.float32)
        with self.lock:
            scores = self.vec @ q
            top = np.argpartition(-scores, min(CANDIDATES, len(scores) - 1))[:CANDIDATES]
            top = top[np.argsort(-scores[top])]
            texts = [self.texts[i] for i in top]
        order = mp.fuse(list(range(len(top))), mp.Keywords(texts).order(report))
        text, shown = "# The report\n\n" + report.strip() + "\n\n## Code chosen for this report, most relevant first\n", 0
        for j in order:
            i = int(top[j])
            places = self.where.get(self.hashes[i]) or []
            if not places:
                continue
            rel, a, b = places[0]
            more = f"   (identical in {len(places) - 1} other places)" if len(places) > 1 else ""
            block = f"\n### {rel} lines {a}-{b}{more}\n" + "\n".join(f"{a + k:5}  {mp.code_packet.clip(s)}" for k, s in enumerate(body_of(self.texts[i]).splitlines())) + "\n"
            if len(text.encode("utf-8")) + len(block.encode("utf-8")) > limit:
                break
            text += block
            shown += 1
        return {"packet": text, "seconds": round(time.perf_counter() - t, 3), "chunks_shown": shown, "searched": len(self.hashes)}

    def copies_of(self, rel):
        rel = rel.replace("\\", "/")
        same = [p for p in self.copies.get(rel, []) if p != rel]
        return {"path": rel, "identical_files": len(same), "shown": same[:30],
                "note": "from the tokenless count index; it is as fresh as that index" if self.copies else "no count index was loaded"}

    def status(self):
        return {"live": True, "refreshing": self.refreshing, "files": len(self.files), "chunks": len(self.hashes), "ram_mb": round(self.ram_mb()),
                "asked": self.asked, "last_refresh": self.last_refresh}


def start(a):
    held = Held(a.root, a.index, a.model, a.count)
    res = reservation.Reservation(a.index)
    if a.reserve:
        n = res.hold_all()
        res.open_append()
        held.saver.reservation = res
        res.pin_memory(held.ram_mb() + 600)
        res.stay_awake()
        res.notes.insert(0, f"files: {n} index pieces reserved; records are added only through the holder")
    ticket = secrets.token_hex(16)   # a random pass made at start-up, written to LIVE.json
    d = Path(a.index)

    def note():
        n = {"pid": os.getpid(), "port": server.server_address[1], "token": ticket, "root": str(Path(a.root).resolve()),
             "reserved": res.notes, "loaded_in_seconds": round(held.load_seconds, 1), "card": held.gpu.device, "since": since, **held.status()}
        tmp = d / "LIVE.json.tmp"
        tmp.write_text(json.dumps(n, indent=1), encoding="utf-8")
        os.replace(tmp, d / "LIVE.json")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.headers.get("X-Token") != ticket:
                return self._send({"error": "wrong or missing token"}, 403)
            b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            held.asked += 1
            try:
                if self.path == "/stop":
                    self._send({"stopping": True})
                    threading.Thread(target=server.shutdown, daemon=True).start()
                    return
                out = {"/ask": lambda: held.ask(b.get("report", ""), int(b.get("max_bytes") or 24000)),
                       "/lines": lambda: held.lines(b["path"], int(b["first"]), int(b["last"])),
                       "/confirm": lambda: held.confirm(b["path"], int(b["line"]), b["quote"]),
                       "/find": lambda: held.find(b["text"], int(b.get("limit") or 20)),
                       "/copies": lambda: held.copies_of(b["path"]),
                       "/refresh": held.refresh,
                       "/status": held.status}[self.path]()
            except KeyError as exc:
                return self._send({"error": f"missing or unknown: {exc}"}, 400)
            self._send(out)
            if self.path == "/refresh":
                note()

        def _send(self, obj, code=200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    since = time.strftime("%Y-%m-%d %H:%M:%S")
    note()
    ram = held.ram_mb()
    print(f"LIVE: {len(held.files):,} files, {len(held.hashes):,} chunks in {ram:,.0f} MB of RAM (limit {a.ram_mb:,} MB), loaded from the SSD copy in "
          f"{held.load_seconds:.1f}s, card {held.gpu.device}, port {server.server_address[1]}" + (" | OVER THE RAM LIMIT" if ram > a.ram_mb else ""), flush=True)

    def keeper():
        while True:
            time.sleep(a.every)
            r = held.refresh()
            note()
            if r.get("changed_files") or r.get("deleted_files"):
                print(f"refresh {held.last_refresh}: {r}", flush=True)
    if a.every > 0:
        threading.Thread(target=keeper, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        held.saver.close()
        res.release()
        (d / "LIVE.json").unlink(missing_ok=True)
        print("stopped: LIVE.json removed", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start")
    s.add_argument("root")
    s.add_argument("index")
    s.add_argument("--model", required=True)
    s.add_argument("--count")
    s.add_argument("--every", type=int, default=300)
    s.add_argument("--ram-mb", type=int, default=3000)
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--reserve", action="store_true", help="lock the index pieces, pin the memory and keep the computer awake")
    k = sub.add_parser("keep", help="run start and bring it back if it ever dies; a stop through the bridge ends both")
    k.add_argument("rest", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    if a.cmd == "keep":
        import subprocess
        while True:
            code = subprocess.run([sys.executable, "-u", __file__, "start", *a.rest]).returncode
            if code == 0:
                print("keep: the holder was stopped on purpose", flush=True)
                return
            print(f"keep: the holder ended with code {code}; starting it again in 2 seconds", flush=True)
            time.sleep(2)
    start(a)


if __name__ == "__main__":
    main()
