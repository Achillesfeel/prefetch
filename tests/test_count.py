"""Offline tests for count.py: the tokenless index. Standard library only."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location("count", scripts / "count.py")
count = importlib.util.module_from_spec(spec)
spec.loader.exec_module(count)


def run(*argv):
    out = io.StringIO()
    old = sys.argv
    sys.argv = ["count.py", *argv]
    try:
        with contextlib.redirect_stdout(out):
            count.main()
    finally:
        sys.argv = old
    return out.getvalue()


class Count(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root, self.index = Path(self.tmp.name, "tree"), Path(self.tmp.name, "index")
        for rel, body in {"a/one.txt": "same words here", "b/copy.txt": "same words here", "b/other.txt": "different text!", "b/alone.md": "x",
                          "a/.env": "KEY=hunter2 pad", "c/credentials/k.txt": "same words here"}.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_possible_copies_are_hashed_and_secrets_never(self):
        out = run("build", str(self.root), str(self.index), "--threads", "2")
        hashed = (self.index / "hashes.tsv").read_text(encoding="utf-8")
        self.assertIn("a/one.txt", hashed)
        self.assertIn("b/copy.txt", hashed)
        self.assertIn("b/other.txt", hashed)        # same size as the pair, so it had to be read to rule it out
        self.assertNotIn("alone.md", hashed)        # a size of its own: never opened
        self.assertNotIn(".env", hashed)
        self.assertNotIn("credentials", hashed)
        self.assertIn("secrets counted, never opened: 2", out)

    def test_report_finds_the_copy_and_what_exists_nowhere_else(self):
        run("build", str(self.root), str(self.index), "--threads", "2")
        out = run("report", str(self.index), "--depth", "1")
        self.assertIn("extra copies: 1 files", out)
        files, hashes = count.load(str(self.index))
        self.assertEqual(hashes["a/one.txt"][2], hashes["b/copy.txt"][2])
        self.assertNotEqual(hashes["a/one.txt"][2], hashes["b/other.txt"][2])

    def test_a_second_build_hashes_nothing_again(self):
        run("build", str(self.root), str(self.index), "--threads", "2")
        before = (self.index / "hashes.tsv").read_text(encoding="utf-8")
        out = run("build", str(self.root), str(self.index), "--threads", "2")
        self.assertIn("to do 0", out)
        self.assertEqual(before, (self.index / "hashes.tsv").read_text(encoding="utf-8"))

    def test_a_changed_file_is_hashed_again(self):
        run("build", str(self.root), str(self.index), "--threads", "2")
        p = self.root / "b/copy.txt"
        p.write_text("same words HERE", encoding="utf-8")
        os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 5_000_000_000))
        out = run("build", str(self.root), str(self.index), "--threads", "2")
        self.assertIn("to do 1", out)

    def test_walk_opens_nothing_and_follows_no_link(self):
        try:
            os.symlink(self.tmp.name, self.root / "loop", target_is_directory=True)
        except OSError:
            self.skipTest("this account cannot create links")
        names = [f[0] for f in count.walk(str(self.root))]
        self.assertFalse(any(n.startswith("loop/") for n in names))


if __name__ == "__main__":
    unittest.main()
