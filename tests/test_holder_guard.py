"""The holder reads only what a refresh would index: never a path outside the root, a secret, or a skipped folder."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "prefetch" / "scripts"))
try:
    import holder
except ImportError as exc:                       # numpy or onnxruntime missing on this machine
    holder = None
    REASON = str(exc)


@unittest.skipIf(holder is None, "holder needs numpy")
class ReadableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "root"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "app.py").write_text("print('hi')\n", encoding="utf-8")
        (self.root / ".env").write_text("TOKEN=x\n", encoding="utf-8")
        (self.root / "credentials").mkdir()
        (self.root / "credentials" / "notes.md").write_text("x\n", encoding="utf-8")
        (self.root / "node_modules").mkdir()
        (self.root / "node_modules" / "lib.js").write_text("x\n", encoding="utf-8")
        (base / "outside.py").write_text("secret = 1\n", encoding="utf-8")
        self.held = holder.Held.__new__(holder.Held)
        self.held.root, self.held.files = self.root, {}
        self.reads = []
        self.held._reindex = lambda rels: self.reads.extend(rels) or 0

    def tearDown(self):
        self.tmp.cleanup()

    def test_refuses_paths_outside_the_root_and_secrets_without_reading(self):
        for rel in ("../outside.py", "src/../../outside.py", str(Path(self.tmp.name) / "outside.py").replace("\\", "/"),
                    "C:/Windows/win.ini", ".env", "credentials/notes.md", "node_modules/lib.js", "", "src//app.py",
                    r"credentials\notes.md", r"node_modules\lib.js", "Credentials/notes.md", "Node_Modules/lib.js",
                    r"\\host\share\x.py", "//host/share/x.py"):
            ok, note = self.held.current(rel)
            self.assertFalse(ok, rel)
            self.assertIn("may read", note, rel)
        self.assertEqual(self.reads, [])

    def test_a_new_code_file_inside_the_root_is_read(self):
        ok, _ = self.held.current("src/app.py")
        self.assertTrue(ok)
        self.assertEqual(self.reads, ["src/app.py"])


@unittest.skipIf(holder is None, "holder needs numpy")
class CardTests(unittest.TestCase):
    def test_a_stalled_embedding_is_seen_and_a_normal_one_is_not(self):
        import time
        h = holder.Held.__new__(holder.Held)
        h.embedding = None
        self.assertEqual(h.stalled(60, 0.05), (0, 0))
        h.embedding = (time.monotonic() - 5, 100)          # 5 s for 100 texts: inside 60 + 5 s
        self.assertEqual(h.stalled(60, 0.05), (0, 0))
        h.embedding = (time.monotonic() - 100, 100)        # 100 s: 35 s past the allowance
        over, n = h.stalled(60, 0.05)
        self.assertGreater(over, 30)
        self.assertEqual(n, 100)

    def test_release_never_waits_behind_a_running_embedding(self):
        import threading
        import time
        h = holder.Held.__new__(holder.Held)
        h.gpu_lock, h.gpu, h.gpu_used, h.gpu_releases = threading.Lock(), object(), 0, 0
        h.gpu_lock.acquire()                                # a stuck embedding holds the card
        t = time.monotonic()
        self.assertFalse(h.release_gpu(1))
        self.assertLess(time.monotonic() - t, 0.5)
        h.gpu_lock.release()
        self.assertTrue(h.release_gpu(1))                   # idle and free: released
        self.assertIsNone(h.gpu)


if __name__ == "__main__":
    unittest.main()
