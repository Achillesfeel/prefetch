"""Offline tests for the size note: prefetch says when a bare-agents run is the better way.

The note is text in a script's own output. It never starts an agent, never refuses, never changes an exit code.
"""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))


def load(name):
    spec = importlib.util.spec_from_file_location(name, scripts / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


packet = load("packet")
fp = load("folder_packet")
count = load("count")
lane = load("lane")


def write(base, files):
    for rel, body in files.items():
        p = Path(base, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8", newline="\n")


def big(n):
    """n bytes of plain text lines."""
    return ("x" * 99 + "\n") * (n // 100) + "y" * (n % 100)


def quiet(fn, *a, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            code = fn(*a, **kw)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue()


class TheNote(unittest.TestCase):
    def test_the_two_sizes_are_named_constants(self):
        self.assertEqual(packet.NOTE_BYTES, 60_000)
        self.assertEqual(packet.SEVERAL_AGENTS_BYTES, 300_000)

    def test_at_the_line_there_is_no_note(self):
        self.assertIsNone(packet.size_note(60_000, 5))
        self.assertIsNone(packet.size_note(0, 0))

    def test_one_byte_over_the_line_recommends_bare_agents(self):
        note = packet.size_note(60_001, 12)
        self.assertIn("60,001 bytes", note)
        self.assertIn("12 files", note)
        self.assertIn("every later call", note)
        self.assertIn("bare-agents", note)
        self.assertIn("one brief for each agent", note)
        self.assertNotIn("several agents", note)

    def test_at_300000_it_is_still_one_agent(self):
        note = packet.size_note(300_000, 40)
        self.assertIn("300,000 bytes", note)
        self.assertNotIn("several agents", note)

    def test_over_300000_it_says_plan_several_agents(self):
        note = packet.size_note(300_001, 1_234)
        self.assertIn("300,001 bytes", note)
        self.assertIn("1,234 files", note)
        self.assertIn("more than one agent's packet", note)
        self.assertIn("several agents", note)

    def test_it_recommends_and_never_says_must(self):
        for n in (60_001, 300_001):
            note = packet.size_note(n, 2)
            self.assertNotIn("must", note.lower())
            self.assertIn("recommended", note)
            self.assertIsNone(re.search(r"\$\d", note))

    def test_one_file_is_said_as_one_file(self):
        self.assertIn("1 file.", packet.size_note(70_000, 1) + ".")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class FolderPacketNote(Base):
    def test_a_folder_over_the_line_gets_a_note_with_the_scan_sizes(self):
        write(self.base / "big", {"a.md": big(40_000), "b.md": big(30_000)})
        code, out = quiet(fp.main, ["--out-dir", str(self.base / "packets"), "--max-bytes", "20000", str(self.base / "big")])
        self.assertEqual(code, 0)
        row = json.loads(out)[0]
        self.assertTrue(row["ok"])
        self.assertLessEqual(row["bytes"], 20_000)          # the packet is capped; the note goes by the folder
        self.assertIn("70,000 bytes", row["note"])
        self.assertIn("2 files", row["note"])

    def test_a_folder_under_the_line_has_no_note_key(self):
        write(self.base / "small", {"a.md": big(1_000)})
        code, out = quiet(fp.main, ["--out-dir", str(self.base / "packets"), str(self.base / "small")])
        self.assertEqual(code, 0)
        self.assertNotIn("note", json.loads(out)[0])

    def test_jsonl_rows_carry_it_too_and_a_failed_row_keeps_its_exit_code(self):
        write(self.base / "big", {"a.md": big(61_000)})
        code, out = quiet(fp.main, ["--jsonl", "--out-dir", str(self.base / "packets"), str(self.base / "big"), str(self.base / "none")])
        self.assertEqual(code, 1)
        rows = [json.loads(line) for line in out.splitlines()]
        self.assertIn("note", rows[0])
        self.assertNotIn("note", rows[1])


class CountNote(Base):
    def run_count(self, *argv):
        old = sys.argv
        sys.argv = ["count.py", *map(str, argv)]
        try:
            return quiet(count.main)
        finally:
            sys.argv = old

    def test_report_ends_with_the_note_over_the_line(self):
        write(self.base / "tree", {"a/one.txt": big(50_000), "b/two.txt": big(20_000)})
        self.run_count("build", self.base / "tree", self.base / "index")
        code, out = self.run_count("report", self.base / "index")
        self.assertIsNone(code)
        last = out.rstrip("\n").splitlines()[-1]
        self.assertIn("70,000 bytes", last)
        self.assertIn("2 files", last)
        self.assertIn("bare-agents", last)

    def test_report_under_the_line_prints_no_note(self):
        write(self.base / "tree", {"a/one.txt": big(500)})
        self.run_count("build", self.base / "tree", self.base / "index")
        code, out = self.run_count("report", self.base / "index")
        self.assertIsNone(code)
        self.assertNotIn("bare-agents", out)


class PacketNote(Base):
    def make(self, files, text):
        root, job = self.base / "root", self.base / "job"
        write(root, files)
        write(job, {"BLOCK.md": text})
        return quiet(packet.main, ["--root", str(root), "--brief", str(job / "BLOCK.md")])

    def test_named_files_over_the_line_give_a_note(self):
        code, out = self.make({"a.py": big(40_000), "b.py": big(25_000)}, "Fix a.py:10 and b.py:20.\n")
        self.assertEqual(code, 0)
        row = json.loads(out)[0]
        self.assertTrue(row["ok"])
        self.assertIn("65,000 bytes", row["note"])
        self.assertIn("2 files", row["note"])

    def test_named_files_under_the_line_have_no_note_key(self):
        code, out = self.make({"a.py": big(4_000), "other.py": big(90_000)}, "Fix a.py:10.\n")
        self.assertEqual(code, 0)
        self.assertNotIn("note", json.loads(out)[0])

    def test_a_failed_row_has_no_note_and_keeps_its_exit_code(self):
        code, out = self.make({"a.py": big(90_000)}, "Fix nothing.\n")
        self.assertEqual(code, 1)
        self.assertNotIn("note", json.loads(out)[0])


class LaneNote(Base):
    def open(self, files):
        root, no_model = self.base / "root", self.base / "no model"
        no_model.mkdir()
        write(root, files)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = lane.main(["open", str(root), str(self.base / "lane"), "--model", str(no_model), "--note", "a run"])
        return code, json.loads(out.getvalue())

    def test_open_over_the_line_gives_a_size_note_and_keeps_the_run_note(self):
        code, out = self.open({"a.md": big(50_000), "src/b.py": big(20_000)})
        self.assertEqual(code, 0)
        self.assertEqual(out["note"], "a run")               # the run's own note is not touched
        self.assertIn("70,000 bytes", out["size_note"])
        self.assertIn("2 files", out["size_note"])

    def test_open_under_the_line_has_no_size_note_key(self):
        code, out = self.open({"a.md": big(500)})
        self.assertEqual(code, 0)
        self.assertNotIn("size_note", out)


if __name__ == "__main__":
    unittest.main()
