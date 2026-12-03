"""Save step for prefetch indexing : progress goes to the SSD in small finished pieces.

Nothing is held in memory beyond one shard (4,096 vectors, about 3 MB). Each full shard is written to a temporary
name and renamed, so a file on disk is always whole. A file's record is written only after every chunk of it is
on disk. So a crash or a kill loses at most the shard in progress, and a restart carries on from the last one.
On a normal end, a stop request or Ctrl-C, the part-filled shard is written too (the dump at process end).

Layout of an index folder:
  manifest.json         model, vector size, shard list, totals: replaced whole each time a shard closes
  vectors-00001.npy     one shard of vectors (float16), with hashes-00001.txt naming each row's chunk
  files.jsonl           one line per finished file: path, size, modified time, and its chunks (first line, last line, hash)
"""
import atexit
import json
import os
from pathlib import Path

import numpy as np

SHARD_ROWS = 4096


class Saver:
    def __init__(self, folder, model_tag, max_tokens):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.manifest = {"model": model_tag, "max_tokens": max_tokens, "dim": None, "shards": [], "vectors": 0, "files": 0}
        m = self.dir / "manifest.json"
        if m.is_file():
            old = json.loads(m.read_text(encoding="utf-8"))
            if (old.get("model"), old.get("max_tokens")) != (model_tag, max_tokens):
                raise SystemExit(f"{self.dir} was built with {old.get('model')} at {old.get('max_tokens')} tokens; use another folder")
            self.manifest = old
        self.known = set()                       # hashes of every chunk already on disk
        for n in self.manifest["shards"]:
            self.known.update((self.dir / f"hashes-{n:05d}.txt").read_text(encoding="ascii").split())
        self.done = {}                           # relative path -> (size, modified time) of finished files
        f = self.dir / "files.jsonl"
        if f.is_file():
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                    self.done[r["p"]] = (r["s"], r["m"])
                except ValueError:
                    pass                         # a line cut off by a crash: that file is simply done again
        self.rows, self.hashes, self.texts, self.pending, self.waiting, self.ready = [], [], [], set(), [], []
        self.seconds = 0.0
        self.closed = False
        self.reservation = None          # set by the holder: then records and new shards go through it
        atexit.register(self.close)

    def add(self, hashes, vectors, texts):
        """Queue newly embedded chunks with their text; a full shard is written at once. The text is kept so a
        restart can reload everything from this folder without opening the project again."""
        for h, v, x in zip(hashes, vectors, texts):
            self.rows.append(v)
            self.hashes.append(h)
            self.texts.append(x)
            self.pending.add(h)
        while len(self.rows) >= SHARD_ROWS:
            self._write(SHARD_ROWS)

    def add_file(self, record):
        """Queue a finished file. It is written once all its chunks are on disk."""
        if any(c[2] in self.pending for c in record["c"]):
            self.waiting.append(record)          # looked at again only when a shard is written
            return
        self.ready.append(record)                # nothing to wait for: written in small batches
        if len(self.ready) >= 200:
            self._records(self.ready)
            self.ready = []

    def _write(self, count):
        import time
        t = time.perf_counter()
        n = (self.manifest["shards"][-1] + 1) if self.manifest["shards"] else 1
        vec = np.stack(self.rows[:count]).astype(np.float16)
        names = self.hashes[:count]
        bodies = self.texts[:count]
        for name in (f"texts-{n:05d}.json", f"vectors-{n:05d}.npy", f"hashes-{n:05d}.txt"):
            tmp = self.dir / (name + ".tmp")
            with open(tmp, "wb") as fh:
                if name.endswith(".npy"):
                    np.save(fh, vec)
                elif name.startswith("texts"):
                    fh.write(json.dumps(bodies, ensure_ascii=False).encode("utf-8"))
                else:
                    fh.write(("\n".join(names) + "\n").encode("ascii"))
            os.replace(tmp, self.dir / name)
            if self.reservation:
                self.reservation.hold(name)
        del self.rows[:count], self.hashes[:count], self.texts[:count]
        self.known.update(names)
        self.pending.difference_update(names)
        self.manifest["shards"].append(n)
        self.manifest["vectors"] += len(names)
        self.manifest["dim"] = int(vec.shape[1])
        self._files()
        tmp = self.dir / "manifest.json.tmp"
        tmp.write_text(json.dumps(self.manifest), encoding="utf-8")
        os.replace(tmp, self.dir / "manifest.json")
        self.seconds += time.perf_counter() - t

    def _files(self):
        """Called when a shard is written or the run ends: write every record that no longer waits for a chunk.
        (The first version ran this for every file, which re-read the whole waiting list each time and slowed
        a 160,000-file build to about 85 files a second.)"""
        ready = self.ready + [r for r in self.waiting if not any(c[2] in self.pending for c in r["c"])]
        self.ready = []
        self._records(ready)
        self.waiting = [r for r in self.waiting if any(c[2] in self.pending for c in r["c"])]

    def _records(self, ready):
        if not ready:
            return
        lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in ready)
        if self.reservation and self.reservation.append_handle:
            self.reservation.append(lines)
        else:
            with open(self.dir / "files.jsonl", "a", encoding="utf-8") as fh:
                fh.write(lines)
        for r in ready:
            self.done[r["p"]] = (r["s"], r["m"])
        self.manifest["files"] = len(self.done)

    def close(self):
        """The dump at process end: write what is left, however the run ended."""
        if self.closed:
            return
        self.closed = True
        if self.rows:
            self._write(len(self.rows))
        self._files()
        tmp = self.dir / "manifest.json.tmp"
        tmp.write_text(json.dumps(self.manifest), encoding="utf-8")
        os.replace(tmp, self.dir / "manifest.json")
