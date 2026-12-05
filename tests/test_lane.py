"""Offline tests for lane.py: hold a big run's folder open, and close it with one short page.

No model and no graphics card. Every lane here is opened with --model pointing at an empty folder, so the model is
missing and the lane is held by the count alone (the path a machine without the packages takes). The holder path
is tested only through a small stand-in that answers /confirm on 127.0.0.1, as test_bridge_output.py does.
"""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

scripts = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts"
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location("lane", scripts / "lane.py")
lane = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lane)


def run(*argv):
    """Run lane.py in this process: (exit code, the one JSON object it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = lane.main([str(a) for a in argv])
    text = out.getvalue()
    try:
        return code, json.loads(text)
    except ValueError:
        return code, text


def write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")


def touch_later(path):
    """Move a file's modified time on by a minute, so a change of time alone is seen whatever the clock grain."""
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 60_000_000_000))


class LaneBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root, self.lane, self.no_model = base / "the root", base / "the lane", base / "no model"
        self.no_model.mkdir()
        write(self.root / "src" / "app.py", "def go():\n    return 'here'\n\n# the end\n")
        write(self.root / "data" / "settings.json", '{"a": 1}\n')
        write(self.root / "notes.md", "first\nsecond\n")
        (self.root / "bin").mkdir()
        (self.root / "bin" / "blob.bin").write_bytes(b"\x00\x01\x02")

    def tearDown(self):
        self.tmp.cleanup()

    def open(self, lane_dir=None, *more):
        return run("open", self.root, lane_dir or self.lane, "--model", self.no_model, "--note", "a test run", *more)


class OpenTests(LaneBase):
    def test_open_writes_the_snapshot_and_lane_json(self):
        code, out = self.open()
        self.assertEqual(code, 0, out)
        self.assertTrue((self.lane / "count-open" / "files.tsv").is_file())
        listed = (self.lane / "count-open" / "files.tsv").read_text(encoding="utf-8")
        for rel in ("src/app.py", "data/settings.json", "bin/blob.bin"):
            self.assertIn(rel, listed)
        info = json.loads((self.lane / "LANE.json").read_text(encoding="utf-8"))
        self.assertEqual(info["state"], "open")
        self.assertFalse(info["held"])
        self.assertEqual(info["note"], "a test run")
        self.assertEqual(Path(info["root"]), self.root.resolve())
        self.assertTrue(info["opened"])
        self.assertTrue(info["why_not_held"])                 # it says what is missing
        self.assertEqual(out["state"], "open")
        self.assertFalse(out["held"])

    def test_a_second_open_is_refused(self):
        self.assertEqual(self.open()[0], 0)
        code, out = self.open()
        self.assertEqual(code, lane.EXIT_STATE)
        self.assertNotEqual(code, 0)
        self.assertIn("open", out["error"])

    def test_a_root_that_is_not_a_folder_is_bad_usage(self):
        code, out = run("open", self.root / "nothing here", self.lane, "--model", self.no_model)
        self.assertEqual(code, lane.EXIT_USAGE)
        self.assertFalse((self.lane / "LANE.json").exists())

    def test_help_has_examples(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as stop:
                lane.main(["--help"])
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("lane.py open", out.getvalue())
        self.assertIn("lane.py close", out.getvalue())


class ChangedTests(LaneBase):
    def test_changed_sees_added_changed_and_deleted_of_any_kind(self):
        self.open()
        write(self.root / "src" / "new.py", "x = 1\n")
        write(self.root / "data" / "added.json", "[]\n")
        write(self.root / "data" / "settings.json", '{"a": 2, "b": 3}\n')     # a new size
        touch_later(self.root / "notes.md")                                  # the same size, a new time
        (self.root / "bin" / "blob.bin").unlink()
        code, out = run("changed", self.lane)
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(out["added"]), ["data/added.json", "src/new.py"])
        self.assertEqual(sorted(out["changed"]), ["data/settings.json", "notes.md"])
        self.assertEqual(out["deleted"], ["bin/blob.bin"])
        self.assertEqual(out["counts"], {"added": 2, "changed": 2, "deleted": 1})

    def test_nothing_changed_gives_empty_lists(self):
        self.open()
        code, out = run("changed", self.lane)
        self.assertEqual(code, 0)
        self.assertEqual(out["counts"], {"added": 0, "changed": 0, "deleted": 0})

    def test_changed_leaves_the_lane_folder_out(self):
        inside = self.root / "lane here"
        self.assertEqual(self.open(inside)[0], 0)
        listed = (inside / "count-open" / "files.tsv").read_text(encoding="utf-8")
        self.assertNotIn("lane here/", listed)
        write(inside / "extra.json", "{}\n")                                 # the lane writes its own files
        write(self.root / "real.txt", "a real change\n")
        code, out = run("changed", inside)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["added"], ["real.txt"])
        self.assertEqual(out["changed"], [])
        self.assertEqual(out["deleted"], [])

    def test_a_folder_that_is_not_a_lane(self):
        code, out = run("changed", self.root)
        self.assertEqual(code, lane.EXIT_NO_LANE)


class CheckTests(LaneBase):
    def findings(self, rows, name="findings.tsv"):
        p = Path(self.tmp.name) / name
        p.write_text("".join("\t".join(map(str, r)) + "\n" for r in rows), encoding="utf-8")
        return p

    def test_check_confirms_a_true_finding_and_rejects_a_false_one_from_disk(self):
        self.open()
        f = self.findings([("src/app.py", 2, '"return \'here\'"'), ("src/app.py", 2, "return 'there'"),
                           ("data/settings.json", 1, '"a": 1'), ("src/app.py", 1, "the end"), ("../outside.txt", 1, "x")])
        out_file = Path(self.tmp.name) / "checked.tsv"
        code, out = run("check", self.lane, f, "--out", out_file)
        self.assertEqual(code, lane.EXIT_NOT_CONFIRMED, out)
        verdicts = [(r["path"], r["verdict"], r["on_that_exact_line"]) for r in out["results"]]
        self.assertEqual(verdicts, [("src/app.py", "CONFIRMED", True), ("src/app.py", "NOT CONFIRMED", False),
                                    ("data/settings.json", "CONFIRMED", True), ("src/app.py", "CONFIRMED", False),
                                    ("../outside.txt", "NOT CONFIRMED", False)])
        self.assertTrue(all(r["how"] == "disk" for r in out["results"][:4]))
        rows = [line.split("\t") for line in out_file.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0][:4], ["src/app.py", "2", "CONFIRMED", "yes"])
        self.assertEqual(rows[1][:4], ["src/app.py", "2", "NOT CONFIRMED", "no"])

    def test_all_confirmed_exits_0(self):
        self.open()
        code, out = run("check", self.lane, self.findings([("notes.md", 2, "second")]), "--out", Path(self.tmp.name) / "c.tsv")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["confirmed"], 1)

    def test_check_goes_through_the_holder_when_it_is_live(self):
        self.open()
        asked = []

        class StandIn(BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                body = json.dumps({"confirmed": True, "on_that_exact_line": True, "found": True, "note": "held"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            (self.lane / "index").mkdir(exist_ok=True)
            (self.lane / "index" / "LIVE.json").write_text(json.dumps({"port": server.server_port, "token": "t"}), encoding="utf-8")
            code, out = run("check", self.lane, self.findings([("src/app.py", 9, "only the stand-in says so")]),
                            "--out", Path(self.tmp.name) / "c.tsv")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(code, 0, out)
        self.assertEqual(asked, [("/confirm", {"path": "src/app.py", "line": 9, "quote": "only the stand-in says so"})])
        self.assertEqual(out["results"][0]["how"], "holder")


class CompareTests(LaneBase):
    def rows(self, name, rows):
        p = Path(self.tmp.name) / name
        p.write_text("# lane check\n" + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
        return p

    def test_two_that_agree(self):
        a = self.rows("a.tsv", [("x.py", "3", "CONFIRMED", "yes", "q", "disk")])
        b = self.rows("b.tsv", [("x.py", "3", "CONFIRMED", "yes", "q", "holder")])
        code, out = run("compare", a, b)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["counts"], {"agree": 1, "differ": 0, "only_a": 0, "only_b": 0})

    def test_two_that_differ(self):
        a = self.rows("a.tsv", [("x.py", "3", "CONFIRMED", "yes", "q", "disk"), ("y.py", "1", "CONFIRMED", "yes", "q", "disk")])
        b = self.rows("b.tsv", [("x.py", "3", "NOT CONFIRMED", "no", "q", "disk"), ("z.py", "2", "CONFIRMED", "no", "q", "disk")])
        code, out = run("compare", a, b)
        self.assertEqual(code, lane.EXIT_DIFFER)
        self.assertNotEqual(code, 0)
        self.assertEqual(out["counts"], {"agree": 0, "differ": 1, "only_a": 1, "only_b": 1})
        self.assertEqual(out["differ"][0]["path"], "x.py")

    def test_two_findings_files(self):
        a = self.rows("a.tsv", [("x.py", "3", "some words")])
        b = self.rows("b.tsv", [("x.py", "3", '"some   words"')])
        self.assertEqual(run("compare", a, b)[0], 0)


class CloseTests(LaneBase):
    def test_close_writes_the_page_and_sets_the_state(self):
        self.open()
        write(self.root / "VERIFY-REPORT.md", "PASS: 7 of 7 findings confirmed\n\nmore detail\n")
        write(self.root / "data" / "settings.json", '{"a": 22}\n')
        (self.root / "bin" / "blob.bin").unlink()
        before = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        code, out = run("close", self.lane)
        self.assertEqual(code, 0, out)
        page = (self.lane / "CLOSE.md").read_text(encoding="utf-8")
        self.assertIn("a test run", page)
        self.assertIn("Added (1)", page)
        self.assertIn("Changed (1)", page)
        self.assertIn("Deleted (1)", page)
        self.assertIn("VERIFY-REPORT.md", page)
        self.assertIn("PASS: 7 of 7 findings confirmed", page)
        self.assertIn("bin/blob.bin", page)
        info = json.loads((self.lane / "LANE.json").read_text(encoding="utf-8"))
        self.assertEqual(info["state"], "closed")
        self.assertTrue(info["closed"])
        self.assertEqual(before, sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")))   # nothing moved
        self.assertEqual(run("close", self.lane)[0], lane.EXIT_STATE)                                          # closed once only
        self.assertEqual(run("status", self.lane)[1]["state"], "closed")

    def test_long_lists_are_cut_at_200(self):
        self.open()
        for i in range(205):
            write(self.root / "many" / f"f{i:03d}.txt", "x\n")
        page_file = Path(self.tmp.name) / "page.md"
        code, out = run("close", self.lane, "--page", page_file)
        self.assertEqual(code, 0, out)
        page = page_file.read_text(encoding="utf-8")
        self.assertIn("Added (205)", page)
        self.assertIn("and 5 more", page)
        self.assertNotIn("many/f204.txt", page)

    def test_a_closed_lane_can_be_opened_again(self):
        self.open()
        run("close", self.lane)
        self.assertEqual(self.open()[0], 0)


class StatusTests(LaneBase):
    def test_status_of_an_open_lane(self):
        self.open()
        code, out = run("status", self.lane)
        self.assertEqual(code, 0)
        self.assertEqual(out["state"], "open")
        self.assertFalse(out["held"])
        self.assertFalse(out["live"])
        self.assertTrue(out["since"])


class NoNamesTests(unittest.TestCase):
    def test_lane_py_names_no_person_or_home(self):
        text = (scripts / "lane.py").read_text(encoding="utf-8")
        for bad in ("Outlook Claude", "C:/Users", "C:\\Users", "/home/"):
            self.assertNotIn(bad, text)

    def test_lane_py_uses_the_standard_library_only(self):
        text = (scripts / "lane.py").read_text(encoding="utf-8")
        for bad in ("import numpy", "import onnxruntime", "import tokenizers", "import holder", "import embed"):
            self.assertNotIn(bad, text)


if __name__ == "__main__":
    unittest.main()
