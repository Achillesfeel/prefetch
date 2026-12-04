#!/usr/bin/env python3
"""Build a meaning packet: the code a plain-language report is about, when the report names no file.

The project is cut into 40-line chunks. Each report ranks them by keywords (BM25, standard library only) and,
when an embedding model and a runtime are present, by meaning on the graphics card. The rankings are merged, and
the best chunks fill the packet up to --max-bytes, numbered. The project is indexed once for all the reports.

It reads only inside --root, never follows a link out of it, and never opens a file that looks like a secret.
Without the optional parts (numpy, onnxruntime, tokenizers and a model folder) it still works, on keywords alone.

Usage:
  meaning_packet.py --root PROJECT --reports-dir REPORTS --out-dir PACKETS [--max-bytes 24000] [--wide-bytes 60000]
  meaning_packet.py --probe [--model-dir DIR]        what this machine has, how fast each device is, and batch sizes
Each REPORTS/<name>.md gives PACKETS/<name>.md, and with --wide-bytes also PACKETS/wide/<name>.md for a second
pass. Prints one JSON row per report: report, out, bytes, method (keywords, or keywords+meaning), ran_on, note.
Exit 0 when every report got a packet, 1 when one failed, 2 when the input is refused.
"""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import folder_packet  # noqa: E402
import packet as code_packet  # noqa: E402

MARKER = "# Meaning packet (built by prefetch meaning_packet.py)"
DEFAULT_MAX_BYTES = 24_000
CHUNK, STEP = 40, 30                      # lines in a chunk, and how far on the next one starts
MAX_FILE_BYTES = 400_000
MAX_TOKENS = 512
DEFAULT_BATCH = 16
BATCHES = {"low": 8, "middle": 16, "upper": 32}
DATA = frozenset((".log", ".out", ".err", ".json", ".jsonl", ".csv", ".tsv", ".lock"))
CODE = frozenset(folder_packet.TEXT) - DATA
MODEL_ENV = "PREFETCH_MODEL_DIR"
DEFAULT_MODEL = Path.home() / ".cache" / "prefetch" / "bge-small-en-v1.5"


# ---- chunks ---------------------------------------------------------------------------------------------------

def chunks(root):
    """Pieces of every code and prose file in the project: (relative path, first line, last line, text)."""
    texts = folder_packet.scan(root)[0]
    out = []
    for rel, size in sorted(texts):
        if Path(rel).suffix.lower() not in CODE or size > MAX_FILE_BYTES:
            continue
        try:
            text = code_packet.decode((Path(root) / rel).read_bytes())[0]
        except OSError:
            continue
        out.extend((rel, a, b, body) for a, b, body, _ in file_chunks(text))
    return out


def file_chunks(text):
    """One file's chunks: (first line, last line, text, hash of the text). The one chunk rule, shared with index.py."""
    lines = text.splitlines()
    out = []
    for a in range(0, max(1, len(lines)), STEP):
        part = lines[a:a + CHUNK]
        if part and any(s.strip() for s in part):
            body = "\n".join(part)
            out.append((a + 1, a + len(part), body, hashlib.blake2b(body.encode("utf-8", "replace"), digest_size=10).hexdigest()))
        if a + CHUNK >= len(lines):
            break
    return out


def as_doc(chunk):
    return f"{chunk[0]}\n{chunk[3]}"


def render(picked, limit, head=""):
    """The chosen chunks in rank order, numbered, never over the byte limit."""
    text = head + "## Code chosen for this report, most relevant first\n"
    for rel, a, b, body in picked:
        block = f"\n### {rel} lines {a}-{b}\n" + "\n".join(
            f"{a + i:5}  {code_packet.clip(s)}" for i, s in enumerate(body.splitlines())) + "\n"
        if len(text.encode("utf-8")) + len(block.encode("utf-8")) > limit:
            break
        text += block
    return text


# ---- keywords (always available) ------------------------------------------------------------------------------

def words(text):
    out = []
    for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]+", text):
        out += [p.lower() for p in re.split(r"_|(?<=[a-z])(?=[A-Z])", w) if len(p) > 2]
    return out


class Keywords:
    """BM25 over the chunks, built once."""

    def __init__(self, docs, k1=1.5, b=0.75):
        self.counts = [Counter(words(d)) for d in docs]
        self.sizes = [sum(c.values()) for c in self.counts]
        self.avg = (sum(self.sizes) / len(docs)) if docs else 1.0
        self.df = Counter(w for c in self.counts for w in c)
        self.k1, self.b = k1, b

    def order(self, query):
        n, scores = len(self.counts), [0.0] * len(self.counts)
        for w in set(words(query)):
            if w not in self.df:
                continue
            idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
            for i, c in enumerate(self.counts):
                f = c.get(w, 0)
                if f:
                    scores[i] += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.sizes[i] / self.avg))
        return sorted(range(n), key=lambda i: (-scores[i], i))


def fuse(*orders, k=60):
    """Reciprocal rank fusion: a chunk ranked high by both methods beats one ranked top by a single method."""
    score = Counter()
    for order in orders:
        for rank, i in enumerate(order):
            score[int(i)] += 1.0 / (k + rank)
    return sorted(score, key=lambda i: (-score[i], i))


# ---- meaning (optional: numpy, onnxruntime, tokenizers and a model folder) -------------------------------------

def model_dir(given=None):
    d = Path(given or os.environ.get(MODEL_ENV) or DEFAULT_MODEL)
    onnx = next((p for p in (d / "onnx" / "model.onnx", d / "model.onnx") if p.is_file()), None)
    return (d, onnx) if onnx and (d / "tokenizer.json").is_file() else (d, None)


def missing_parts(given=None):
    """What stands between this machine and meaning ranking: an empty list means it can run."""
    import importlib.util
    lacking = [m for m in ("numpy", "onnxruntime", "tokenizers") if importlib.util.find_spec(m) is None]
    d, onnx = model_dir(given)
    if onnx is None:
        lacking.append(f"a model in {d} (model.onnx and tokenizer.json)")
    return lacking


def devices():
    """The devices this onnxruntime build can use, as names for --device."""
    import onnxruntime as ort
    have = ort.get_available_providers()
    out = ["cpu"]
    if "CUDAExecutionProvider" in have:
        out.append("cuda")
    if "DmlExecutionProvider" in have:
        out += [f"dml:{i}" for i in range(4)]
    return out


class Embedder:
    def __init__(self, given, device, batch=DEFAULT_BATCH, pool="cls"):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np, self.batch, self.pool = np, batch, pool
        d, onnx = model_dir(given)
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding(length=MAX_TOKENS)
        so = ort.SessionOptions()
        so.enable_mem_pattern = False
        so.log_severity_level = 3
        if device == "cpu":
            prov = ["CPUExecutionProvider"]
        elif device == "cuda":
            prov = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        else:
            prov = [("DmlExecutionProvider", {"device_id": int(device.split(":")[1])}), "CPUExecutionProvider"]
        self.sess = ort.InferenceSession(str(onnx), so, providers=prov)
        self.inputs = [i.name for i in self.sess.get_inputs()]
        self.device = device
        self.fell_back = device != "cpu" and self.sess.get_providers()[0] == "CPUExecutionProvider"

    def embed(self, texts):
        np, out = self.np, []
        for i in range(0, len(texts), self.batch):
            part = list(texts[i:i + self.batch])
            real = len(part)
            enc = self.tok.encode_batch(part + [""] * (self.batch - real))   # one fixed shape: compiled once
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                    "token_type_ids": np.zeros((self.batch, MAX_TOKENS), dtype=np.int64)}
            hidden = self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            if self.pool == "cls":
                vec = hidden[:, 0, :]
            else:
                mask = feed["attention_mask"][:, :, None].astype(np.float32)
                vec = (hidden * mask).sum(1) / np.maximum(mask.sum(1), 1)
            out.append((vec / np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-9))[:real])
        return np.vstack(out)


PROBE_BATCH = 4
CHOICE_FILE = "prefetch-device.json"


class quiet:
    """Silence the runtime's own error text while a device that may not exist is tried."""

    def __enter__(self):
        sys.stderr.flush()
        self.saved, self.null = os.dup(2), os.open(os.devnull, os.O_WRONLY)
        os.dup2(self.null, 2)

    def __exit__(self, *exc):
        os.dup2(self.saved, 2)
        os.close(self.saved)
        os.close(self.null)


def time_device(given, device, pool):
    """Chunks a second on one device, or None when the device cannot run the model."""
    sample = ["def example(value):\n    return value + 1\n" * 12] * PROBE_BATCH
    try:
        with quiet():
            e = Embedder(given, device, PROBE_BATCH, pool)
            if e.fell_back:
                return None
            e.embed(sample)                   # load and compile
            t = time.time()
            e.embed(sample)
        return round(PROBE_BATCH / max(time.time() - t, 1e-6), 1)
    except Exception:                         # no such device, or a model the device cannot run
        return None


def fastest(given, pool, fresh=False):
    """(device name, {device: chunks a second}) over every device that works. A laptop often lists its built-in
    graphics chip before its real card, so the choice is made by timing, not by order. The answer is kept beside
    the model, so only the first run pays for the timing; --probe times again."""
    import onnxruntime as ort
    keep = model_dir(given)[0] / CHOICE_FILE
    if not fresh:
        try:
            saved = json.loads(keep.read_text(encoding="utf-8"))
            if saved.get("runtime") == ort.__version__ and saved.get("fastest") in devices():
                return saved["fastest"], saved.get("chunks_per_second", {})
        except (OSError, ValueError):
            pass
    speeds, cards_over = {}, False
    for d in devices():
        if d.startswith("dml:") and cards_over:
            continue
        s = time_device(given, d, pool)
        if s is None:
            cards_over = cards_over or d.startswith("dml:")   # graphics devices are numbered without gaps
        else:
            speeds[d] = s
    best = max(speeds, key=speeds.get) if speeds else "cpu"
    try:
        keep.write_text(json.dumps({"runtime": ort.__version__, "fastest": best, "chunks_per_second": speeds}), encoding="utf-8")
    except OSError:
        pass
    return best, speeds


# ---- the job --------------------------------------------------------------------------------------------------

def build_all(root, reports, out_dir, max_bytes, wide_bytes, embedders=None, note=""):
    """embedders: none, one, or several models; each adds one ranking to the merge."""
    cs = chunks(root)
    docs = [as_doc(c) for c in cs]
    kw = Keywords(docs)
    embedders = [] if not embedders or not docs else embedders if isinstance(embedders, (list, tuple)) else [embedders]
    vecs = [e.embed(docs) for e in embedders]
    method = "keywords+meaning" if vecs else "keywords"
    rows = []
    for index, report in enumerate(reports):
        row = {"index": index, "report": report.name, "ok": False, "method": method,
               "ran_on": embedders[0].device if vecs else "cpu", "models": len(vecs)}
        if note:
            row["note"] = note
        try:
            text = code_packet.decode(report.read_bytes())[0].strip()
        except OSError as exc:
            rows.append(row | {"error": str(exc)})
            continue
        if not text or not cs:
            rows.append(row | {"error": "the report is empty" if not text else "the project has no code or prose files"})
            continue
        order = kw.order(text)
        if vecs:
            orders = [order]
            for e, v in zip(embedders, vecs):
                q = e.embed([text])[0]
                orders.append(sorted(range(len(cs)), key=lambda i: (-float(v[i] @ q), i)))
            order = fuse(*orders)
        head = f"{MARKER}\nA script chose this code for the report below; the files themselves are the truth.\n\n# The report\n\n{text}\n\n"
        targets = [(out_dir / report.name, max_bytes)] + ([(out_dir / "wide" / report.name, wide_bytes)] if wide_bytes else [])
        blocked = next((str(p) for p, _ in targets if p.exists() and not code_packet.is_packet(p, MARKER)), None)
        if blocked:
            rows.append(row | {"error": f"{blocked} exists and is not a meaning packet; not replaced"})
            continue
        for path, limit in targets:
            path.parent.mkdir(parents=True, exist_ok=True)
            body = render([cs[i] for i in order], limit, head)
            path.write_text(body, encoding="utf-8", newline="\n")
        rows.append(row | {"ok": True, "out": str(targets[0][0]), "bytes": len(render([cs[i] for i in order], max_bytes, head).encode("utf-8")),
                           "chunks_in_project": len(cs)})
    return rows


def probe(given, pool):
    lacking = missing_parts(given)
    out = {"model_dir": str(model_dir(given)[0]), "missing": lacking, "batch_sizes": BATCHES,
           "example": "On one laptop (8 GB graphics card, 16 logical processors) a 33-million-parameter model ran at 95 chunks a "
                      "second on the card against 10 on the processor. Batch 16 used about 1 GB of the card's memory. Loading "
                      "three models at batch 32 used 6.3 GB and ran well; batch 64 filled all 8 GB and stalled."}
    if lacking:
        out["method"] = "keywords"
        out["to_enable_meaning"] = "pip install numpy onnxruntime-directml tokenizers (Windows, any graphics card) or onnxruntime-gpu " \
                                   "(NVIDIA with CUDA), then put an ONNX embedding model with its tokenizer.json in the model folder."
        return out
    best, speeds = fastest(given, pool, fresh=True)
    out |= {"method": "keywords+meaning", "chunks_per_second": speeds, "fastest": best}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build meaning packets: the code each plain-language report is about.")
    ap.add_argument("--root", help="The project folder. Nothing outside it is read.")
    ap.add_argument("--reports-dir", help="A folder of reports, one *.md each.")
    ap.add_argument("--report", action="append", default=[], help="One report file; repeat for more.")
    ap.add_argument("--out-dir", help="Where the packets go: <out-dir>/<report name>.")
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, help=f"A packet's size limit (default {DEFAULT_MAX_BYTES:,}).")
    ap.add_argument("--wide-bytes", type=int, default=0, help="Also write a larger packet per report in <out-dir>/wide, for a second pass.")
    ap.add_argument("--model-dir", action="append", help=f"An embedding model's folder (default: ${MODEL_ENV}, else {DEFAULT_MODEL}). "
                    "Repeat it to merge the rankings of several models; add @mean to a folder whose model needs mean pooling.")
    ap.add_argument("--device", default="auto", help="auto (time each device and use the fastest), cpu, cuda, or dml:N.")
    ap.add_argument("--batch", default=str(DEFAULT_BATCH), help="Chunks embedded at once: a number, or low, middle or upper (8, 16, 32).")
    ap.add_argument("--keywords-only", action="store_true", help="Skip meaning ranking even when it is available.")
    ap.add_argument("--probe", action="store_true", help="Say what this machine has and how fast each device is, then stop.")
    ap.add_argument("--jsonl", action="store_true", help="Print each row as one JSON line.")
    a = ap.parse_args(argv)
    models = [(m[:-5], "mean") if m and m.endswith("@mean") else (m, "cls") for m in (a.model_dir or [None])]
    if a.probe:
        print(json.dumps([probe(d, pool) for d, pool in models] if len(models) > 1 else probe(*models[0]), indent=1))
        return 0
    batch = BATCHES.get(a.batch) or (int(a.batch) if a.batch.isdigit() else 0)
    if not a.root or not a.out_dir or not (a.reports_dir or a.report):
        ap.error("give --root, --out-dir and either --reports-dir or --report")
    if not Path(a.root).is_dir():
        ap.error(f"not a folder: {a.root}")
    if not 1 <= batch <= 256 or a.max_bytes < 2000 or (a.wide_bytes and a.wide_bytes <= a.max_bytes):
        ap.error("--batch takes 1 to 256 (or low, middle, upper); --max-bytes at least 2000; --wide-bytes more than --max-bytes")
    reports = [Path(p) for p in a.report] + (sorted(Path(a.reports_dir).glob("*.md")) if a.reports_dir else [])
    if not reports:
        ap.error("no reports found")
    embedders, note = [], ""
    for given, pool in ([] if a.keywords_only else models):
        lacking = missing_parts(given)
        if lacking:
            note = "keywords only; meaning ranking needs: " + ", ".join(lacking)
            break
        device = fastest(given, pool)[0] if a.device == "auto" else a.device
        try:
            e = Embedder(given, device, batch, pool)
            if e.fell_back:
                e.device = "cpu"
            embedders.append(e)
        except Exception as exc:
            note = f"a model did not load on {device}: {type(exc).__name__}"
    rows = build_all(Path(a.root), reports, Path(a.out_dir), a.max_bytes, a.wide_bytes, embedders, note)
    print("\n".join(json.dumps(r) for r in rows) if a.jsonl else json.dumps(rows, indent=1))
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
