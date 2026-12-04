"""Offline tests for index.py. The embedder is not needed for these, so a stand-in module takes its place."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
import unittest.mock

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))
stubs = {"embed": types.ModuleType("embed")}
if importlib.util.find_spec("numpy") is None:
    stubs["numpy"] = types.ModuleType("numpy")
with unittest.mock.patch.dict(sys.modules, stubs):
    spec = importlib.util.spec_from_file_location("index", scripts / "index.py")
    index = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(index)


class ToDoTests(unittest.TestCase):
    def test_file_is_redone_when_size_or_modified_time_changed(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ("same.py", "touched.py", "grown.py", "new.py"):
                (root / name).write_text("x = 1\n", encoding="utf-8")
            st = {n: (root / n).stat() for n in ("same.py", "touched.py", "grown.py")}
            done = {n: (s.st_size, s.st_mtime_ns) for n, s in st.items()}
            os.utime(root / "touched.py", ns=(st["touched.py"].st_atime_ns, st["touched.py"].st_mtime_ns + 5_000_000_000))
            done["grown.py"] = (st["grown.py"].st_size + 1, st["grown.py"].st_mtime_ns)
            texts = [(n, (root / n).stat().st_size) for n in ("same.py", "touched.py", "grown.py", "new.py")]
            self.assertEqual(index.to_do(root, texts, done), ["touched.py", "grown.py", "new.py"])

    def test_index_uses_the_one_chunker(self):
        self.assertIs(index.file_chunks, index.mp.file_chunks)
        text = "".join(f"line {i}" + chr(10) for i in range(1, 76))
        self.assertEqual([c[:2] for c in index.file_chunks(text)], [(1, 40), (31, 70), (61, 75)])


if __name__ == "__main__":
    unittest.main()
