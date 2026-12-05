"""Tokenless index : count every file in a tree and find the copies. No model, no card, no tokens.

  count.py build ROOT INDEX [--threads auto] [--seconds N] [--meter 15]
  count.py report INDEX [--depth 2] [--top 40]

build has two steps and can be stopped and started at any point:
  1. Count: walk the tree and note every file's path, size and modified time. Nothing is opened.
  2. Hash: open only the files that share their size with another file (a file with a size of its own cannot be a
     copy), and hash them. Each hash is written to the SSD as it is made, so a stop or a crash loses nothing.
A file whose size and modified time are unchanged is never hashed twice. Links and junctions are never followed.
A file whose name looks like a secret, or that sits in a credentials folder, is counted and never opened.

--threads auto times 1, 4, 8 and 16 readers on the first files and keeps the fastest: that is the live tuning,
and the best number depends on the SSD and on what else is using it.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import packet as code_packet  # noqa: E402  (the secret-name rules)

BLOCK = 1 << 20


def walk(root):
    """Every file under root: (relative path, size, modified time, secret?). Opens nothing, follows no link."""
    out, stack, secret_dirs = [], [("", False)], code_packet.SECRET_FOLDERS
    while stack:
        rel, hidden = stack.pop()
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
                    stack.append((r, hidden or e.name.lower() in secret_dirs))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    out.append((r, st.st_size, st.st_mtime_ns, hidden or code_packet.looks_secret(e.name)))
            except OSError:
                continue
    return out


def file_hash(path):
    h = hashlib.blake2b(digest_size=16)
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(BLOCK)
                if not b:
                    break
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def tune(root, sample):
    """Files a second with 1, 4, 8 and 16 readers, each on its own slice of the sample."""
    out, n = {}, max(1, len(sample) // 4)
    for i, threads in enumerate((1, 4, 8, 16)):
        part = sample[i * n:(i + 1) * n]
        if not part:
            break
        t = time.perf_counter()
        with ThreadPoolExecutor(threads) as pool:
            list(pool.map(lambda r: file_hash(os.path.join(root, r[0])), part))
        dt = time.perf_counter() - t
        out[threads] = (round(len(part) / dt), round(sum(r[1] for r in part) / 1e6 / dt, 1))
    return out


def build(a):
    root, out = a.root, Path(a.index)
    out.mkdir(parents=True, exist_ok=True)
    t = time.perf_counter()
    files = walk(root)
    count_s = time.perf_counter() - t
    total = sum(f[1] for f in files)
    print(f"count: {len(files):,} files, {total / 1e9:.2f} GB in {count_s:.0f}s ({len(files) / max(count_s, 1e-6):,.0f} files/s, nothing opened)", flush=True)
    with open(out / "files.tsv.tmp", "w", encoding="utf-8", newline="\n") as fh:
        for r, s, m, sec in files:
            fh.write(f"{s}\t{m}\t{int(sec)}\t{r}\n")
    os.replace(out / "files.tsv.tmp", out / "files.tsv")
    done = {}
    hp = out / "hashes.tsv"
    if hp.is_file():
        for line in hp.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t", 3)
            if len(parts) == 4:
                done[parts[3]] = (int(parts[0]), int(parts[1]), parts[2])
    sizes = Counter(f[1] for f in files if f[1] > 0 and not f[3])
    todo = [f for f in files if f[1] > 0 and not f[3] and sizes[f[1]] > 1 and done.get(f[0], (None, None))[:2] != (f[1], f[2])]
    alone = sum(1 for f in files if f[1] > 0 and not f[3] and sizes[f[1]] == 1)
    print(f"hash: {alone:,} files have a size of their own and are not opened | {len(done):,} already hashed | to do {len(todo):,} "
          f"({sum(f[1] for f in todo) / 1e9:.2f} GB) | secrets counted, never opened: {sum(1 for f in files if f[3]):,}", flush=True)
    threads = a.threads
    if threads == "auto":
        if len(todo) >= 2000:
            speeds = tune(root, todo[:2000])
            threads = max(speeds, key=lambda k: speeds[k][0])
            print(f"tuning (files/s, MB/s) by readers: {speeds} -> {threads} readers", flush=True)
        else:
            threads = 8
    threads = int(threads)
    t0, n, nbytes, last = time.perf_counter(), 0, 0, time.perf_counter()
    deadline = t0 + a.seconds if a.seconds else None
    why = "finished"
    with open(hp, "a", encoding="utf-8", newline="\n") as fh, ThreadPoolExecutor(threads) as pool:
        for start in range(0, len(todo), 2000):
            if deadline and time.perf_counter() > deadline:
                why = f"stopped at {a.seconds}s"
                break
            if (out / "STOP").exists():
                why = "stopped by the STOP file"
                break
            part = todo[start:start + 2000]
            for f, h in zip(part, pool.map(lambda r: file_hash(os.path.join(root, r[0])), part)):
                if h:
                    fh.write(f"{f[1]}\t{f[2]}\t{h}\t{f[0]}\n")
                n += 1
                nbytes += f[1]
            fh.flush()
            if time.perf_counter() - last >= a.meter:
                last, dt = time.perf_counter(), time.perf_counter() - t0
                print(f"{dt:6.0f}s hashed {n:,}/{len(todo):,} | {nbytes / 1e6:,.0f} MB | {n / dt:,.0f} files/s, {nbytes / 1e6 / dt:,.1f} MB/s | {threads} readers", flush=True)
    dt = time.perf_counter() - t0
    print(f"{why} | hashed {n:,} files, {nbytes / 1e9:.2f} GB in {dt:.0f}s ({n / max(dt, 1e-6):,.0f} files/s, {nbytes / 1e6 / max(dt, 1e-6):,.1f} MB/s)", flush=True)


def load(index):
    d = Path(index)
    files = []
    for line in (d / "files.tsv").read_text(encoding="utf-8").splitlines():
        s, m, sec, r = line.split("\t", 3)
        files.append((r, int(s), int(m), sec == "1"))
    hashes = {}
    if (d / "hashes.tsv").is_file():
        for line in (d / "hashes.tsv").read_text(encoding="utf-8").splitlines():
            p = line.split("\t", 3)
            if len(p) == 4:
                hashes[p[3]] = (int(p[0]), int(p[1]), p[2])
    return files, hashes


def report(a):
    files, hashes = load(a.index)
    key = {}                                   # path -> content key; a file with a size of its own is its own key
    groups = defaultdict(list)
    for r, s, m, sec in files:
        h = hashes.get(r)
        if h and h[:2] == (s, m):
            key[r] = h[2]
            groups[h[2]].append(r)
    total = sum(f[1] for f in files)
    dup_files = sum(len(v) - 1 for v in groups.values() if len(v) > 1)
    size_of = {f[0]: f[1] for f in files}
    dup_bytes = sum(size_of[v[0]] * (len(v) - 1) for v in groups.values() if len(v) > 1)
    sizes = Counter(f[1] for f in files if f[1] > 0 and not f[3])
    waiting = sum(1 for f in files if f[1] > 0 and not f[3] and sizes[f[1]] > 1 and f[0] not in key)
    print(f"{len(files):,} files, {total / 1e9:.2f} GB | extra copies: {dup_files:,} files, {dup_bytes / 1e9:.2f} GB "
          f"({dup_bytes / max(total, 1):.0%} of the space) | still to hash: {waiting:,}")
    def top(path):
        return "/".join(path.split("/")[:a.depth])
    stat = defaultdict(lambda: [0, 0, 0, 0, 0, 0])   # files, bytes, files with a copy outside, bytes of those, files copied only inside, bytes
    for r, s, m, sec in files:
        me = top(r)
        row = stat[me]
        row[0] += 1
        row[1] += s
        k = key.get(r)
        if k and len(groups[k]) > 1:
            if any(top(o) != me for o in groups[k]):
                row[2] += 1
                row[3] += s
            else:
                row[4] += 1
                row[5] += s
    print(f"\n{'folder':46} {'files':>8} {'MB':>8} {'copy also outside':>18} {'MB':>7} {'copied only inside':>19} {'MB':>7} {'nowhere else MB':>16}")
    for name, v in sorted(stat.items(), key=lambda kv: -kv[1][1])[:a.top]:
        print(f"{name[:46]:46} {v[0]:>8,} {v[1] / 1e6:>8,.0f} {v[2]:>18,} {v[3] / 1e6:>7,.0f} {v[4]:>19,} {v[5] / 1e6:>7,.0f} {(v[1] - v[3] - v[5]) / 1e6:>16,.0f}")
    (Path(a.index) / "report.json").write_text(json.dumps({k: v for k, v in stat.items()}), encoding="utf-8")
    note = code_packet.size_note(total, len(files))
    if note:
        print(f"\n{note}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("root")
    b.add_argument("index")
    b.add_argument("--threads", default="auto")
    b.add_argument("--seconds", type=int, default=0)
    b.add_argument("--meter", type=float, default=15)
    r = sub.add_parser("report")
    r.add_argument("index")
    r.add_argument("--depth", type=int, default=2)
    r.add_argument("--top", type=int, default=40)
    a = ap.parse_args()
    {"build": build, "report": report}[a.cmd](a)


if __name__ == "__main__":
    main()
