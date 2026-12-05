"""Offline tests for the owner's GPU and speed work carried into prefetch (5 December):
two models by default, length buckets for packets, and the index's token budget by token limit.
No model, graphics card or extra package is needed: model folders are made up in a temp folder and the
embedder is a stand-in. One test uses a real model, and is skipped when the model or a package is missing."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location("meaning_packet", scripts / "meaning_packet.py")
mp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mp)

stubs = {"embed": types.ModuleType("embed")}
if importlib.util.find_spec("numpy") is None:
    stubs["numpy"] = types.ModuleType("numpy")
else:
    import numpy  # noqa: F401  (loaded before the stand-ins, so leaving them does not unload it)
with unittest.mock.patch.dict(sys.modules, stubs):
    ispec = importlib.util.spec_from_file_location("index_for_gpu_tests", scripts / "index.py")
    index = importlib.util.module_from_spec(ispec)
    ispec.loader.exec_module(index)


def fake_model(folder):
    (folder / "onnx").mkdir(parents=True, exist_ok=True)
    (folder / "onnx" / "model.onnx").write_bytes(b"")
    (folder / "tokenizer.json").write_text("{}", encoding="utf-8")
    return folder


class StandIn:
    """Takes the place of meaning_packet.Embedder: scores by the word 'datetime'."""
    made = []

    def __init__(self, given, device, batch=16, pool="cls"):
        self.given, self.device, self.pool, self.fell_back = given, device, pool, False
        StandIn.made.append((given, pool))

    def embed(self, texts):
        return [Vec(1.0 if "datetime" in t else 0.0) for t in texts]


class Vec:
    def __init__(self, x):
        self.x = x

    def __matmul__(self, other):
        return self.x * other.x

    def __float__(self):
        return float(self.x)


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = mp.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


class TwoModelsByDefault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.cache, self.lab = base / "cache", base / "lab"
        self.cache.mkdir()
        self.lab.mkdir()
        self.root, self.reports, self.out = base / "proj", base / "reports", base / "packets"
        (self.root / "app").mkdir(parents=True)
        (self.root / "app" / "dates.py").write_text("import datetime\n\ndef day(t):\n    return datetime.date.fromisoformat(t)\n", encoding="utf-8")
        self.reports.mkdir()
        (self.reports / "a.md").write_text("A bad day string is not rejected.\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != mp.MODEL_ENV}
        self.patches = [unittest.mock.patch.object(mp, "MODEL_PLACES", (self.cache, self.lab)),
                        unittest.mock.patch.dict(os.environ, env, clear=True)]
        for p in self.patches:
            p.start()
        StandIn.made = []

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def build(self, *extra):
        with unittest.mock.patch.object(mp, "Embedder", StandIn), \
             unittest.mock.patch.object(mp, "fastest", return_value=("cpu", {})), \
             unittest.mock.patch.object(mp, "missing_parts", side_effect=lambda g=None: [] if g and Path(g).is_dir() else [f"a model in {g}"]):
            code, out = run("--root", str(self.root), "--reports-dir", str(self.reports), "--out-dir", str(self.out), *extra)
        return code, json.loads(out)[0]

    def test_both_of_his_models_when_both_are_installed(self):
        bge = fake_model(self.cache / "bge-small-en-v1.5")
        jina = fake_model(self.lab / "jina-embeddings-v2-base-code")
        self.assertEqual(mp.default_models(), [(str(bge), "cls"), (str(jina), "mean")])

    def test_the_short_folder_names_from_the_reference_page_count_too(self):
        bge = fake_model(self.lab / "bge-small")
        jina = fake_model(self.lab / "jina-code")
        self.assertEqual(mp.default_models(), [(str(bge), "cls"), (str(jina), "mean")])

    def test_one_model_when_only_one_is_installed(self):
        jina = fake_model(self.cache / "jina-embeddings-v2-base-code")
        self.assertEqual(mp.default_models(), [(str(jina), "mean")])

    def test_no_model_means_the_old_single_default(self):
        self.assertEqual(mp.default_models(), [(None, "cls")])

    def test_the_model_variable_still_wins(self):
        fake_model(self.cache / "bge-small-en-v1.5")
        fake_model(self.cache / "jina-embeddings-v2-base-code")
        with unittest.mock.patch.dict(os.environ, {mp.MODEL_ENV: "X:/mine"}):
            self.assertEqual(mp.default_models(), [("X:/mine", "cls")])

    def test_a_build_with_no_model_dir_merges_both(self):
        fake_model(self.cache / "bge-small-en-v1.5")
        fake_model(self.cache / "jina-embeddings-v2-base-code")
        code, row = self.build()
        self.assertEqual((code, row["method"], row["models"]), (0, "keywords+meaning", 2))
        self.assertEqual([pool for _, pool in StandIn.made], ["cls", "mean"])

    def test_one_model_missing_keeps_the_other(self):
        bge = fake_model(self.cache / "bge-small-en-v1.5")
        code, row = self.build("--model-dir", str(bge), "--model-dir", str(self.cache / "nothing-here") + "@mean")
        self.assertEqual((code, row["method"], row["models"]), (0, "keywords+meaning", 1))
        self.assertNotIn("keywords only", row.get("note", ""))
        self.assertIn("nothing-here", row["note"])

    def test_no_model_at_all_is_keywords_without_an_error(self):
        code, row = self.build()
        self.assertEqual((code, row["ok"], row["method"], row["models"]), (0, True, "keywords", 0))
        self.assertIn("keywords only", row["note"])

    def test_probe_says_which_models_it_will_use(self):
        bge = fake_model(self.cache / "bge-small-en-v1.5")
        jina = fake_model(self.cache / "jina-embeddings-v2-base-code")
        with unittest.mock.patch.object(mp, "missing_parts", return_value=[]), \
             unittest.mock.patch.object(mp, "fastest", return_value=("cpu", {"cpu": 1.0})):
            code, out = run("--probe")
        got = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(len(got), 2)
        for one in got:
            self.assertEqual(one["will_use"], [f"{bge} (cls)", f"{jina} (mean)"])

    def test_probe_with_no_model_says_keywords(self):
        with unittest.mock.patch.object(mp, "missing_parts", return_value=["onnxruntime"]):
            code, out = run("--probe")
        got = json.loads(out)
        self.assertEqual((code, got["method"], got["will_use"]), (0, "keywords", "keywords only"))


class LengthBuckets(unittest.TestCase):
    def test_each_chunk_goes_to_the_smallest_bucket_that_holds_it(self):
        groups = mp.plan([3, 64, 65, 200, 512, 300], budget=8192)
        self.assertEqual({length: sorted(i for b in groups if b[0] == length for i in b[1]) for length, _ in groups},
                         {64: [0, 1], 128: [2], 256: [3], 512: [4, 5]})

    def test_rows_in_a_batch_are_the_budget_over_the_length(self):
        groups = mp.plan([500] * 40 + [10] * 200, budget=8192)
        self.assertEqual(sorted(len(rows) for length, rows in groups if length == 512), [8, 16, 16])
        self.assertEqual(sorted(len(rows) for length, rows in groups if length == 64), [72, 128])

    def test_batch_sixteen_at_512_tokens_is_his_best_budget(self):
        self.assertEqual(mp.budget_for(16), 8192)
        self.assertEqual(mp.budget_for(mp.DEFAULT_BATCH), 8192)


@unittest.skipIf(mp.missing_parts(str(mp.DEFAULT_MODEL)), "needs numpy, onnxruntime, tokenizers and a model in ~/.cache/prefetch")
class BucketsGiveTheSameVectors(unittest.TestCase):
    def test_bucketed_vectors_match_full_padding(self):
        import numpy as np
        texts = ["def f(x):\n    return x + 1\n", "import datetime\n" * 60, "a short line"]
        e = mp.Embedder(str(mp.DEFAULT_MODEL), "cpu", 4, "cls")
        got = np.asarray(e.embed(texts), dtype=np.float32)
        e.tok.enable_padding(length=mp.MAX_TOKENS)
        enc = e.tok.encode_batch(texts)
        feed = {"input_ids": np.array([x.ids for x in enc], dtype=np.int64),
                "attention_mask": np.array([x.attention_mask for x in enc], dtype=np.int64)}
        feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
        hidden = e.sess.run(None, {k: v for k, v in feed.items() if k in e.inputs})[0][:, 0, :]
        want = hidden / np.linalg.norm(hidden, axis=1, keepdims=True)
        self.assertGreater(float(np.min((got * want).sum(1))), 0.999)


class IndexBudget(unittest.TestCase):
    def parsed(self, *argv):
        got = {}
        with unittest.mock.patch.object(index, "build", side_effect=lambda a: got.update(vars(a))), \
             unittest.mock.patch.object(sys, "argv", ["index.py", "build", "R", "I", "--model", "M", *argv]):
            index.main()
        return got

    def test_budget_follows_the_token_limit(self):
        self.assertEqual([index.default_budget(n) for n in (128, 256, 512)], [4096, 4096, 8192])

    def test_default_is_4096_at_256_and_8192_at_512(self):
        self.assertEqual(self.parsed()["token_budget"], 4096)
        self.assertEqual(self.parsed("--max-tokens", "512")["token_budget"], 8192)

    def test_a_given_budget_is_kept(self):
        self.assertEqual(self.parsed("--token-budget", "16384")["token_budget"], 16384)

    def test_readers_and_meter_flags(self):
        got = self.parsed()
        self.assertEqual((got["readers"], got["meter"]), (16, 10))
        got = self.parsed("--readers", "4", "--meter", "30")
        self.assertEqual((got["readers"], got["meter"]), (4, 30))


class ModelPlacesBelongToNoOneMachine(unittest.TestCase):
    """The places searched for a default model: the user's own cache, plus any the user names. No path
    of one PC is written into the script."""

    def places(self, extra):
        code = "import json, meaning_packet as mp; print(json.dumps([str(p) for p in mp.MODEL_PLACES]))"
        env = {k: v for k, v in os.environ.items() if k != "PREFETCH_MODEL_PLACES"}
        env.update(extra)
        done = subprocess.run([sys.executable, "-c", code], cwd=str(scripts), env=env,
                              capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_the_only_default_place_is_the_users_own_cache(self):
        self.assertEqual(self.places({}), [str(Path.home() / ".cache" / "prefetch")])

    def test_more_places_come_from_the_environment_in_order(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            got = self.places({"PREFETCH_MODEL_PLACES": a + os.pathsep + b})
            self.assertEqual(got[1:], [str(Path(a)), str(Path(b))])


if __name__ == "__main__":
    unittest.main()
