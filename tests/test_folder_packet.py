"""Offline tests for folder_packet.py: a folder packed into one file for an agent that has no tools."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location("folder_packet", scripts / "folder_packet.py")
fp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fp)


def make(base, files):
    for rel, content in files.items():
        p = Path(base, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8", newline="\n")


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = fp.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


class FolderPacket(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "proj"
        self.out = self.base / "packets"

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, files, **kw):
        make(self.root, files)
        return fp.build(self.root, kw.get("max_bytes", 300_000), kw.get("head", 2_500))

    def test_tree_counts_and_contents(self):
        text, facts = self.build({"README.md": "hello\n", "src/a.py": "x = 1\n", "src/deep/b.py": "y = 2\n", "img/p.png": b"\x89PNG\x00\x00"})
        self.assertTrue(text.startswith(fp.MARKER + "\n"))
        self.assertEqual((facts["files"], facts["text_files"], facts["shown"]), (4, 3, 3))
        self.assertIn("- src/deep: 1 files", text)
        self.assertIn("### README.md (6 bytes, whole)\nhello\n", text)
        self.assertIn(".py 2", text)
        self.assertNotIn("p.png (", text)
        self.assertIn("(Shown: all 3 text files.)", text)
        self.assertNotIn("were cut", text)

    def test_logs_are_shown_but_after_notes_and_code(self):
        text, facts = self.build({"run/out.log": "run 1 ok\n", "z.py": "code\n", "zz/NOTE.md": "note\n"})
        places = [text.index(f"### {name} ") for name in ("zz/NOTE.md", "z.py", "run/out.log")]
        self.assertEqual(places, sorted(places))
        self.assertEqual(facts["shown"], 3)

    def test_notes_come_before_code_and_shallow_before_deep(self):
        text, _ = self.build({"a.py": "code\n", "z/deep/NOTES.md": "deep note\n", "z/REPORT.md": "report\n", "TOP.txt": "top\n"})
        places = [text.index(f"### {name} ") for name in ("TOP.txt", "z/REPORT.md", "z/deep/NOTES.md", "a.py")]
        self.assertEqual(places, sorted(places))

    def test_never_over_the_limit_and_says_what_was_cut(self):
        files = {f"n{i:02}.md": "word " * 400 for i in range(30)}
        text, facts = self.build(files, max_bytes=8_000)
        self.assertLessEqual(len(text.encode("utf-8")), 8_000)
        self.assertLess(facts["shown"], 30)
        self.assertIn(f"(Shown: the start of {facts['shown']} of 30 text files.", text)

    def test_head_limits_each_file(self):
        text, _ = self.build({"big.md": "A" * 100 + "\n" + "B" * 5_000}, head=150)
        self.assertIn("A" * 100, text)
        self.assertIn("### big.md (5,101 bytes, first 150 shown)", text)
        self.assertLess(text.count("B"), 100)

    def test_secrets_are_counted_and_never_opened(self):
        text, facts = self.build({".env": "KEY=hunter2\n", "credentials/pass.md": "hunter2\n", "token.json": '{"t": "hunter2"}',
                                  "conf/id_rsa.txt": "hunter2\n", "ok.md": "fine\n"})
        self.assertNotIn("hunter2", text)
        self.assertEqual(facts["secrets_skipped"], 4)
        self.assertEqual(facts["shown"], 1)

    def test_package_and_cache_folders_are_left_out(self):
        text, facts = self.build({"node_modules/x/index.js": "x\n", ".venv/lib/a.py": "x\n", "__pycache__/a.md": "x\n", "a.md": "kept\n"})
        self.assertEqual(facts["files"], 1)
        self.assertNotIn("node_modules", text)

    def test_binary_file_with_a_text_name_is_skipped(self):
        text, facts = self.build({"data.json": b"\x00\x01\x02binary", "a.md": "kept\n"})
        self.assertEqual(facts["shown"], 1)
        self.assertNotIn("data.json (", text)

    def test_a_cut_inside_a_character_does_not_break_the_text(self):
        text, _ = self.build({"a.md": "é" * 400}, head=101)
        self.assertNotIn("�", text)

    def test_one_long_line_is_clipped(self):
        text, _ = self.build({"min.js": "x" * 2_000})
        self.assertIn("more characters]", text)

    def test_same_folder_same_packet(self):
        files = {"a.md": "one\n", "b/c.py": "two\n"}
        self.assertEqual(self.build(files)[0], self.build(files)[0])

    def test_a_link_out_of_the_folder_is_not_followed(self):
        make(self.root, {"a.md": "inside\n"})
        make(self.base / "outside", {"secret-plan.md": "outside text\n"})
        try:
            os.symlink(self.base / "outside", self.root / "link", target_is_directory=True)
        except OSError:
            self.skipTest("this account cannot create links")
        text, _ = fp.build(self.root, 300_000, 2_500)
        self.assertNotIn("outside text", text)

    def test_cli_writes_one_packet_per_folder_and_rows(self):
        make(self.root, {"a.md": "one\n"})
        make(self.base / "other", {"b.md": "two\n"})
        code, out = run("--out-dir", str(self.out), str(self.root), str(self.base / "other"))
        rows = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([Path(r["out"]).name for r in rows], ["proj.md", "other.md"])
        self.assertTrue(all(r["ok"] and r["bytes"] > 0 for r in rows))
        self.assertIn("one", (self.out / "proj.md").read_text(encoding="utf-8"))

    def test_folders_with_the_same_name_do_not_overwrite_each_other(self):
        make(self.base / "x/run", {"a.md": "from x\n"})
        make(self.base / "y/run", {"a.md": "from y\n"})
        code, out = run("--out-dir", str(self.out), str(self.base / "x/run"), str(self.base / "y/run"))
        self.assertEqual([Path(r["out"]).name for r in json.loads(out)], ["x-run.md", "y-run.md"])

    def test_missing_folder_is_a_failed_row_and_the_rest_still_build(self):
        make(self.root, {"a.md": "one\n"})
        code, out = run("--out-dir", str(self.out), str(self.base / "nope"), str(self.root), "--jsonl")
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(code, 1)
        self.assertEqual([(r["ok"], r.get("error")) for r in rows], [(False, "not a folder"), (True, None)])

    def test_an_existing_file_that_is_not_a_packet_is_not_replaced(self):
        make(self.root, {"a.md": "one\n"})
        make(self.out, {"proj.md": "my own notes\n"})
        code, out = run("--out-dir", str(self.out), str(self.root))
        self.assertEqual(code, 1)
        self.assertEqual((self.out / "proj.md").read_text(encoding="utf-8"), "my own notes\n")
        run("--out-dir", str(self.base / "p2"), str(self.root))
        self.assertEqual(run("--out-dir", str(self.base / "p2"), str(self.root))[0], 0)

    def test_silly_limits_are_refused(self):
        self.assertEqual(run("--out-dir", str(self.out), str(self.base), "--max-bytes", "10")[0], 2)


if __name__ == "__main__":
    unittest.main()
