"""Warm index for prefetch : index a folder tree once, keep it on the SSD, and only redo what changed.

  index.py build ROOT INDEX --model DIR [--seconds N] [--max-tokens 256] [--token-budget N] [--readers 16] [--meter 10]
  index.py status INDEX

build can be stopped and started as often as you like: it stops cleanly at --seconds, when a file named STOP
appears in INDEX, or on Ctrl-C, and the next build carries on. A file is redone only when its size or modified
time changed. A chunk whose exact text was seen before, anywhere in the tree, is never embedded twice.

The meter prints, every --meter seconds (default 10): files done of files to do, megabytes read, chunks seen, chunks that were
new, the rates, and where the time went. Three things can limit a run and the meter names the one that does:
  SSD   reading the files          CPU   cutting, hashing and tokenising          GPU   embedding

--token-budget is the tokens in one card call. Left out, it follows the token limit: 4,096 up to 256 tokens and
8,192 above, the fastest the owner's tuning found (tune.log: 128 and 256 tokens best at 4,096, 512 best at 8,192).
"""
import argparse
import json
import queue
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import embed as gpu  # noqa: E402
import meaning_packet as mp  # noqa: E402  (chunk rules, secret rules)
import save  # noqa: E402

EMBED_AT = 1024           # new chunks gathered before the card is called
READERS = 16              # files read at once: an SSD answers several requests together
METER_S = 10              # seconds between meter lines
CHUNK, STEP = mp.CHUNK, mp.STEP
file_chunks = mp.file_chunks     # the one chunker lives in meaning_packet.py; holder.py reaches it as index.file_chunks


class Meter:
    def __init__(self):
        self.t0 = time.perf_counter()
        self.n = {"files": 0, "bytes": 0, "chunks": 0, "new": 0, "todo": 0}
        self.s = {"ssd": 0.0, "cpu": 0.0, "starved": 0.0, "blocked": 0.0}

    def line(self, g, saver):
        dt = time.perf_counter() - self.t0
        n, cpu = self.n, self.s["cpu"] + g.seconds["tokenise"]
        parts = {"SSD": self.s["ssd"], "CPU": cpu, "GPU": g.seconds["card"]}
        # Who waits on whom decides it. Reader seconds are summed over all readers, so they cannot be compared with the card's.
        limit = "GPU" if self.s["blocked"] > self.s["starved"] else ("SSD" if parts["SSD"] > parts["CPU"] else "CPU")
        return (f"{dt:6.0f}s files {n['files']:,}/{n['todo']:,} | {n['bytes'] / 1e6:,.0f} MB read | chunks {n['chunks']:,}, new {n['new']:,} "
                f"({n['new'] / max(1, n['chunks']):.0%}) | {n['files'] / dt:,.0f} files/s, {n['bytes'] / 1e6 / dt:,.1f} MB/s, "
                f"{g.chunks / max(g.seconds['card'], 1e-6):,.0f} new chunks/s on the card | time: SSD {parts['SSD']:.0f}s, CPU {parts['CPU']:.0f}s, "
                f"GPU {parts['GPU']:.0f}s, save {saver.seconds:.1f}s | limited by {limit}")


def default_budget(max_tokens):
    """Tokens in one card call when --token-budget is not given: smaller for short limits."""
    return 4096 if max_tokens <= 256 else 8192


def to_do(root, texts, done):
    """Files to redo: new ones, and finished ones whose size or modified time changed."""
    todo = []
    for rel, size in texts:
        try:
            now = (size, (Path(root) / rel).stat().st_mtime_ns)
        except OSError:
            continue
        if done.get(rel) != now:
            todo.append(rel)
    return todo


def build(a):
    root, out = Path(a.root), Path(a.index)
    g = gpu.Gpu(a.model, max_tokens=a.max_tokens, token_budget=a.token_budget)
    saver = save.Saver(out, Path(a.model).name, a.max_tokens)
    meter = Meter()
    t = time.perf_counter()
    texts = [(rel, size) for rel, size in mp.folder_packet.scan(root)[0]
             if Path(rel).suffix.lower() in mp.CODE and size <= mp.MAX_FILE_BYTES]
    scan_s = time.perf_counter() - t
    todo = to_do(root, texts, saver.done)
    meter.n["todo"] = len(todo)
    print(f"scan: {len(texts):,} text files in {scan_s:.0f}s ({len(texts) / max(scan_s, 1e-6):,.0f} files/s) | already indexed "
          f"{len(texts) - len(todo):,} | to do {len(todo):,} | on disk {len(saver.known):,} chunks | card {g.device}", flush=True)
    stop = threading.Event()
    q = queue.Queue(maxsize=256)

    def load_one(rel):
        p = root / rel
        try:
            t1 = time.perf_counter()
            st = p.stat()
            data = p.read_bytes()
            t2 = time.perf_counter()
            cs = file_chunks(mp.code_packet.decode(data)[0])
            return rel, st.st_size, st.st_mtime_ns, len(data), cs, t2 - t1, time.perf_counter() - t2
        except OSError:
            return None

    def reader():
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(a.readers) as pool:        # many readers: an SSD answers several requests at once
            for start in range(0, len(todo), 512):
                if stop.is_set():
                    break
                for item in pool.map(load_one, todo[start:start + 512]):
                    if item is None:
                        continue
                    meter.s["ssd"] += item[5]
                    meter.s["cpu"] += item[6]
                    t4 = time.perf_counter()
                    q.put(item[:5])
                    meter.s["blocked"] += time.perf_counter() - t4
        q.put(None)

    def ticker():
        while not stop.wait(a.meter):
            print(meter.line(g, saver), flush=True)

    threading.Thread(target=reader, daemon=True).start()
    threading.Thread(target=ticker, daemon=True).start()
    buf_h, buf_t, seen = [], [], set()
    deadline = time.perf_counter() + a.seconds if a.seconds else None
    why = "finished"

    def flush():
        if buf_h:
            saver.add(buf_h, g.embed(buf_t), buf_t)
            buf_h.clear()
            buf_t.clear()

    try:
        while True:
            if deadline and time.perf_counter() > deadline:
                why = f"stopped at {a.seconds}s"
                break
            if (out / "STOP").exists():
                why = "stopped by the STOP file"
                break
            t1 = time.perf_counter()
            item = q.get()
            meter.s["starved"] += time.perf_counter() - t1
            if item is None:
                break
            rel, size, mtime, nbytes, cs = item
            for a1, b1, body, h in cs:
                meter.n["chunks"] += 1
                if h not in saver.known and h not in seen:
                    seen.add(h)
                    buf_h.append(h)
                    buf_t.append(f"{rel}\n{body}")
                    meter.n["new"] += 1
            if len(buf_h) >= EMBED_AT:
                flush()
            saver.pending.update(buf_h)            # this file must wait for the chunks still in the buffer
            saver.add_file({"p": rel, "s": size, "m": mtime, "c": [[x[0], x[1], x[3]] for x in cs]})
            meter.n["files"] += 1
            meter.n["bytes"] += nbytes
    except KeyboardInterrupt:
        why = "stopped by Ctrl-C"
    stop.set()
    flush()
    saver.close()
    print(meter.line(g, saver), flush=True)
    print(f"{why} | index now holds {saver.manifest['files']:,} files and {saver.manifest['vectors']:,} vectors in {len(saver.manifest['shards'])} shards "
          f"| the card waited for files {meter.s['starved']:.0f}s; the reader waited for the card {meter.s['blocked']:.0f}s", flush=True)


def status(a):
    m = json.loads((Path(a.index) / "manifest.json").read_text(encoding="utf-8"))
    size = sum(f.stat().st_size for f in Path(a.index).iterdir() if f.is_file())
    print(json.dumps({"files": m["files"], "vectors": m["vectors"], "shards": len(m["shards"]), "model": m["model"],
                      "max_tokens": m["max_tokens"], "index_mb": round(size / 1e6, 1)}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("root")
    b.add_argument("index")
    b.add_argument("--model", required=True)
    b.add_argument("--seconds", type=int, default=0)
    b.add_argument("--max-tokens", type=int, default=256)
    b.add_argument("--token-budget", type=int, default=0, help="Tokens in one card call (default: 4096 up to 256 tokens, else 8192).")
    b.add_argument("--readers", type=int, default=READERS, help=f"Files read at once (default {READERS}).")
    b.add_argument("--meter", type=float, default=METER_S, help=f"Seconds between meter lines (default {METER_S}).")
    s = sub.add_parser("status")
    s.add_argument("index")
    a = ap.parse_args()
    if a.cmd == "build" and not a.token_budget:
        a.token_budget = default_budget(a.max_tokens)
    {"build": build, "status": status}[a.cmd](a)


if __name__ == "__main__":
    main()
