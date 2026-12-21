"""Offline tests for packet.py: a context packet built from a brief and a root folder."""
import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
import unittest.mock


script = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts/packet.py"
spec = importlib.util.spec_from_file_location("packet", script)
packet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packet)

FIXED = datetime(2026, 12, 3, 21, 10, 0, tzinfo=timezone.utc)


def lines(n, word="line"):
    return "".join(f"{word} {i}\n" for i in range(1, n + 1))


def make(base, files):
    for rel, content in files.items():
        p = Path(base, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8", newline="\n")


def run(args, clock=lambda: FIXED):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = packet.main(args, clock=clock)
        except SystemExit as e:
            code = e.code
    text = out.getvalue().strip()
    try:
        rows = json.loads(text) if text else []
    except ValueError:
        rows = [json.loads(line) for line in text.splitlines()]
    return code, rows, err.getvalue()


class Lab(unittest.TestCase):
    """A root folder and a brief folder beside it, both in a fresh temporary folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "root"
        self.root.mkdir()
        self.job = self.tmp / "job"
        self.job.mkdir()

    def brief(self, text, name="BLOCK.md"):
        p = self.job / name
        p.write_text(text, encoding="utf-8")
        return p

    def build(self, text, *extra, clock=lambda: FIXED):
        b = self.brief(text)
        code, rows, err = run(["--root", str(self.root), "--brief", str(b), *extra], clock=clock)
        out = self.job / "PREFETCH.md"
        body = out.read_text(encoding="utf-8") if out.exists() else None
        return code, rows, err, body


class Excerpts(Lab):
    def test_a_named_line_gives_the_lines_within_span_with_numbers(self):
        make(self.root, {"pkg/mod.py": lines(100)})
        code, rows, err, body = self.build("Fix `pkg/mod.py:50` please.\n", "--span", "5")
        self.assertEqual(code, 0, err)
        self.assertTrue(rows[0]["ok"], rows)
        self.assertEqual(rows[0]["files"], ["pkg/mod.py"])
        self.assertIn("### `pkg/mod.py` lines 45-55 of 100", body)
        self.assertRegex(body, r"(?m)^ +50  line 50$")
        self.assertRegex(body, r"(?m)^ +45  line 45$")
        self.assertRegex(body, r"(?m)^ +55  line 55$")
        self.assertNotIn("line 44\n", body)
        self.assertNotIn("line 56\n", body)

    def test_a_path_with_no_line_gives_a_short_file_whole_and_a_long_file_its_start(self):
        make(self.root, {"short.py": lines(10), "long.py": lines(50)})
        code, rows, err, body = self.build("See short.py and long.py.\n", "--span", "5")
        self.assertEqual(code, 0, err)
        self.assertIn("### `short.py` lines 1-10 of 10", body)
        self.assertIn("### `long.py` lines 1-10 of 50", body)
        self.assertNotIn("line 11\n", body)

    def test_overlapping_ranges_of_one_file_are_merged_and_apart_ones_kept_apart(self):
        make(self.root, {"m.py": lines(200)})
        code, rows, err, body = self.build("m.py:20 and m.py:26 and m.py:150\n", "--span", "5")
        self.assertEqual(code, 0, err)
        self.assertIn("### `m.py` lines 15-31 of 200", body)
        self.assertIn("### `m.py` lines 145-155 of 200", body)
        self.assertEqual(len(re.findall(r"(?m)^ +20  line 20$", body)), 1)
        self.assertEqual(rows[0]["files"], ["m.py"])


class Layout(Lab):
    def setUp(self):
        super().setUp()
        make(self.root, {"pkg/spine.py": lines(5), "tests/test_spine.py": "from pkg import spine\n",
                         "a/util.py": "1\n", "b/util.py": "2\n"})
        self.text = "pkg/spine.py:3, lib/util.py, .env\n"

    def test_marker_line_then_a_two_line_note_with_the_stated_time(self):
        code, rows, err, body = self.build(self.text)
        self.assertEqual(code, 0, err)
        first, note1, note2 = body.split("\n")[:3]
        self.assertEqual(first, packet.MARKER)
        self.assertIn("built by a script from `BLOCK.md`", note1)
        self.assertIn("2026-12-03 21:10 UTC", note2)
        self.assertIn("the files themselves are the truth", note2)

    def test_sections_come_in_the_stated_order_and_commands_are_verbatim(self):
        cmd1, cmd2 = 'python -m unittest tests.test_spine -k "save check"', "python -I -B check.py --fast"
        code, rows, err, body = self.build(self.text, "--command", cmd1, "--command", cmd2)
        self.assertEqual(code, 0, err)
        heads = re.findall(r"(?m)^## .*$", body)
        self.assertEqual(heads, ["## How to run", "## The code the brief names", "## Tests that already touch it",
                                 "## Not found", "## Not included"])
        self.assertIn(f"\n{cmd1}\n{cmd2}\n", section(body, "How to run"))
        self.assertLess(body.index(cmd1), body.index(cmd2))

    def test_no_commands_means_no_how_to_run_section(self):
        code, rows, err, body = self.build(self.text)
        self.assertIsNone(section(body, "How to run"))

    def test_same_input_gives_the_same_bytes_apart_from_the_time(self):
        _, _, _, one = self.build(self.text)
        (self.job / "PREFETCH.md").unlink()
        _, _, _, two = self.build(self.text)
        later = lambda: datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        _, _, _, three = self.build(self.text, clock=later)
        self.assertEqual(one, two)
        self.assertNotEqual(one, three)
        self.assertEqual(one.replace("2026-12-03 21:10 UTC", "T"), three.replace("2027-01-02 03:04 UTC", "T"))


class SizeCap(Lab):
    ORDER = ["tests/test_alpha.py (test mentions)", "gamma.py lines 20-80 of 100", "beta.py lines 20-80 of 100",
             "alpha.py lines 20-80 of 100"]

    def setUp(self):
        super().setUp()
        make(self.root, {name: lines(100, word=f"{name} statement number") for name in ("alpha.py", "beta.py", "gamma.py")})
        make(self.root, {"tests/test_alpha.py": "from x import alpha\n" * 5})
        self.text = "alpha.py:50 then beta.py:50 then gamma.py:50\n"

    def test_dropping_starts_with_test_mentions_then_the_lowest_ranked_excerpt(self):
        code, rows, err, full = self.build(self.text, "--max-bytes", "1000000")
        size = len(full.encode("utf-8"))
        (self.job / "PREFETCH.md").unlink()
        code, rows, err, body = self.build(self.text, "--max-bytes", str(size - 1))
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["dropped"], self.ORDER[:1])
        self.assertIsNone(section(body, "Tests that already touch it"))
        self.assertIn("`tests/test_alpha.py` (test mentions): dropped for size", section(body, "Not included"))

    def test_windows_narrow_before_a_named_place_is_dropped(self):
        code, rows, err, full = self.build(self.text, "--max-bytes", "1000000")
        (self.job / "PREFETCH.md").unlink()
        code, rows, err, body = self.build(self.text, "--max-bytes", str(len(full.encode("utf-8")) * 2 // 3))
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["dropped"], self.ORDER[:1])
        for name in ("alpha.py", "beta.py", "gamma.py"):
            self.assertRegex(body, rf"### `{name}` lines (\d+)-(\d+) of 100")
            lo, hi = map(int, re.search(rf"### `{name}` lines (\d+)-(\d+) of 100", body).groups())
            self.assertTrue(lo <= 38 and hi >= 62 and (lo, hi) != (20, 80), (lo, hi))

    def test_the_packet_never_exceeds_max_bytes_and_drops_in_priority_order(self):
        for cap in range(1000, 13000, 700):
            with self.subTest(cap=cap):
                out = self.job / "PREFETCH.md"
                if out.exists():
                    out.unlink()
                code, rows, err, body = self.build(self.text, "--max-bytes", str(cap))
                self.assertEqual(code, 0, err)
                size = out.stat().st_size
                self.assertLessEqual(size, cap)
                self.assertEqual(rows[0]["bytes"], size)
                dropped = rows[0]["dropped"]
                self.assertEqual(dropped, self.ORDER[:len(dropped)])
                for item in dropped:
                    path, _, rest = item.partition(" ")
                    self.assertIn(f"`{path}` {rest}: dropped for size", body)


class FailedRows(Lab):
    def assertFailed(self, code, rows, words):
        self.assertEqual(code, 1)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["ok"])
        self.assertIn(words, rows[0]["error"])
        self.assertEqual((rows[0]["bytes"], rows[0]["files"]), (0, []))
        self.assertFalse((self.job / "PREFETCH.md").exists(), "a failed item wrote a packet")

    def test_an_empty_brief_is_a_failed_row(self):
        code, rows, err, body = self.build("  \n\n")
        self.assertFailed(code, rows, "the brief is empty")

    def test_a_brief_that_names_no_file_is_a_failed_row(self):
        code, rows, err, body = self.build("Make the save check stricter.\n")
        self.assertFailed(code, rows, "the brief names no file")

    def test_a_brief_whose_files_are_all_unreadable_is_a_failed_row(self):
        code, rows, err, body = self.build("gone/nowhere.py and .env\n")
        self.assertFailed(code, rows, "none of the files the brief names could be read")

    def test_a_missing_root_is_a_failed_row(self):
        b = self.brief("ok.py\n")
        code, rows, err = run(["--root", str(self.tmp / "no-such-root"), "--brief", str(b)])
        self.assertFailed(code, rows, "root folder not found")

    def test_a_missing_brief_is_a_failed_row(self):
        code, rows, err = run(["--root", str(self.root), "--brief", str(self.job / "NOPE.md")])
        self.assertFailed(code, rows, "brief not found")

    def test_a_max_bytes_too_small_for_the_header_is_a_failed_row(self):
        make(self.root, {"ok.py": lines(3)})
        code, rows, err, body = self.build("ok.py\n", "--max-bytes", "50")
        self.assertFailed(code, rows, "too small")


class OutFile(Lab):
    def setUp(self):
        super().setUp()
        make(self.root, {"ok.py": lines(3)})

    def test_out_defaults_to_prefetch_md_beside_the_brief_and_can_be_set(self):
        b = self.brief("ok.py\n")
        code, rows, err = run(["--root", str(self.root), "--brief", str(b)])
        self.assertEqual((code, rows[0]["out"]), (0, str(self.job / "PREFETCH.md")))
        other = self.tmp / "elsewhere" / "P.md"
        other.parent.mkdir()
        code, rows, err = run(["--root", str(self.root), "--brief", str(b), "--out", str(other)])
        self.assertEqual((code, rows[0]["out"]), (0, str(other)))
        self.assertTrue(other.read_text(encoding="utf-8").startswith(packet.MARKER + "\n"))

    def test_an_existing_packet_is_replaced(self):
        (self.job / "PREFETCH.md").write_text(packet.MARKER + "\nold\n", encoding="utf-8")
        code, rows, err, body = self.build("ok.py\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("old", body)

    def test_an_existing_file_that_is_not_a_packet_is_refused_and_left_alone(self):
        (self.job / "PREFETCH.md").write_text("# My own notes\n", encoding="utf-8")
        code, rows, err, body = self.build("ok.py\n")
        self.assertEqual(code, 1)
        self.assertFalse(rows[0]["ok"])
        self.assertIn("not a packet", rows[0]["error"])
        self.assertEqual(body, "# My own notes\n")


class Arguments(Lab):
    def test_bad_arguments_exit_2_before_any_work(self):
        b = self.brief("ok.py\n")
        for args in [[], ["--brief", str(b)], ["--root", str(self.root)],
                     ["--root", str(self.root), "--brief", str(b), "--span", "0"],
                     ["--root", str(self.root), "--brief", str(b), "--max-bytes", "0"]]:
            with self.subTest(args=args):
                code, rows, err = run(args)
                self.assertEqual(code, 2)
                self.assertEqual(rows, [])
        self.assertFalse((self.job / "PREFETCH.md").exists())


class ListFile(Lab):
    def setUp(self):
        super().setUp()
        make(self.root, {"ok.py": lines(100), "tests/test_ok.py": "import ok\n"})
        self.briefs = []
        for name in ("one", "two", "three"):
            d = self.job / name
            d.mkdir()
            (d / "BLOCK.md").write_text("ok.py:50\n", encoding="utf-8")
            self.briefs.append(d / "BLOCK.md")

    def write_list(self, items, encoding="utf-8"):
        p = self.tmp / "items.jsonl"
        p.write_bytes("".join(json.dumps(i) + "\n" for i in items).encode(encoding))
        return p

    def test_rows_come_in_input_order_and_a_failed_item_does_not_stop_the_rest(self):
        items = [{"root": str(self.root), "brief": str(self.briefs[0]), "span": 1, "commands": ["python -m unittest"]},
                 {"root": str(self.tmp / "missing"), "brief": str(self.briefs[1])},
                 {"root": str(self.root), "brief": str(self.briefs[2]), "out": str(self.tmp / "three.md"),
                  "max_bytes": 5000, "tests": ["nothing/*.py"]}]
        code, rows, err = run(["--list-file", str(self.write_list(items)), "--span", "2"])
        self.assertEqual(code, 1, err)
        self.assertEqual([r["index"] for r in rows], [0, 1, 2])
        self.assertEqual([r["ok"] for r in rows], [True, False, True])
        self.assertIn("root folder not found", rows[1]["error"])
        one = (self.briefs[0].parent / "PREFETCH.md").read_text(encoding="utf-8")
        self.assertIn("`ok.py` lines 49-51 of 100", one)
        self.assertIn("python -m unittest", one)
        self.assertEqual(rows[0]["tests"], ["tests/test_ok.py"])
        three = (self.tmp / "three.md").read_text(encoding="utf-8")
        self.assertIn("`ok.py` lines 48-52 of 100", three)
        self.assertEqual(rows[2]["tests"], [])
        self.assertEqual(set(rows[0]), {"index", "brief", "out", "ok", "bytes", "files", "tests", "dropped", "error"})

    def test_a_utf16_list_file_is_read_and_jsonl_prints_one_line_per_item(self):
        items = [{"root": str(self.root), "brief": str(b)} for b in self.briefs]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = packet.main(["--list-file", str(self.write_list(items, "utf-16")), "--jsonl"], clock=lambda: FIXED)
        self.assertEqual(code, 0, err.getvalue())
        printed = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["index"] for r in printed], [0, 1, 2])
        self.assertTrue(all(r["ok"] for r in printed))

    def test_a_bad_list_file_exits_2_and_builds_nothing(self):
        good = {"root": str(self.root), "brief": str(self.briefs[0])}
        cases = {"not json": "{oops\n", "no brief": json.dumps({"root": str(self.root)}) + "\n",
                 "unknown key": json.dumps({**good, "spam": 1}) + "\n",
                 "wrong type": json.dumps({**good, "span": "wide"}) + "\n",
                 "not an object": "[1, 2]\n", "empty": "\n\n"}
        for label, text in cases.items():
            with self.subTest(case=label):
                p = self.tmp / "bad.jsonl"
                p.write_text(json.dumps(good) + "\n" + text, encoding="utf-8")
                code, rows, err = run(["--list-file", str(p)]) if label != "empty" else run(
                    ["--list-file", str(self.write_list([]))])
                self.assertEqual(code, 2, label)
                self.assertEqual(rows, [])
                self.assertFalse((self.briefs[0].parent / "PREFETCH.md").exists())
        undecodable = self.tmp / "u.jsonl"
        undecodable.write_bytes(b"\xff\xfe\x00\xd8\x00")
        code, rows, err = run(["--list-file", str(undecodable)])
        self.assertEqual(code, 2)
        self.assertIn("u.jsonl", err)
        code, rows, err = run(["--list-file", str(self.tmp / "absent.jsonl")])
        self.assertEqual(code, 2)


class Odd(Lab):
    def test_a_line_past_the_end_is_noted_and_the_file_start_shown(self):
        make(self.root, {"m.py": lines(100)})
        code, rows, err, body = self.build("m.py:900\n", "--span", "5")
        self.assertEqual(code, 0, err)
        self.assertIn("### `m.py` lines 1-10 of 100", body)
        self.assertIn("`m.py:900`: line 900 is past the end of the file (100 lines)", section(body, "Not included"))

    def test_an_empty_file_is_named_as_empty(self):
        make(self.root, {"empty.py": "", "ok.py": lines(2)})
        code, rows, err, body = self.build("empty.py:3 and ok.py\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["empty.py", "ok.py"])
        self.assertIn("### `empty.py` is empty", body)

    def test_it_runs_as_an_isolated_script(self):
        import subprocess
        import sys
        make(self.root, {"ok.py": lines(3)})
        b = self.brief("ok.py\n")
        run_ = subprocess.run([sys.executable, "-I", "-B", str(script), "--root", str(self.root), "--brief", str(b)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(run_.returncode, 0, run_.stderr)
        self.assertTrue(json.loads(run_.stdout)[0]["ok"])


class BriefPaths(Lab):
    def test_punctuation_in_a_folder_does_not_select_a_different_file(self):
        make(self.root, {"jobs/quote#1/offer.py": "requested\n", "1/offer.py": "different\n",
                         "jobs/#!draft.{A}/rev.py": "revision\n"})
        code, rows, err, body = self.build(r"jobs/quote#1/offer.py:1 and jobs\#!draft.{A}\rev.py:1!")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["jobs/quote#1/offer.py", "jobs/#!draft.{A}/rev.py"])
        self.assertIn("requested", body)
        self.assertIn("revision", body)
        self.assertNotIn("different", body)

    def test_windows_and_posix_paths_with_a_trailing_line_both_resolve(self):
        make(self.root, {"assistant/job.py": lines(600), "assistant/spine.py": lines(100)})
        code, rows, err, body = self.build("- **Where:** assistant\\job.py:538\n- also assistant/spine.py:70\n",
                                           "--span", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["assistant/job.py", "assistant/spine.py"])
        self.assertIn("### `assistant/job.py` lines 536-540 of 600", body)
        self.assertIn("### `assistant/spine.py` lines 68-72 of 100", body)

    def test_prose_versions_urls_emails_and_code_names_are_not_taken_for_files(self):
        make(self.root, {"ok.py": lines(3)})
        brief = ("Fix the bug, e.g. in os.path or gate.WriteRefused and site_file.check_bytes; "
                 "see v1.2.3, bob@example.com and https://example.com/a.py. Mutant: identity.note_x. File: ok.py.\n")
        code, rows, err, body = self.build(brief)
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["ok.py"])
        self.assertIsNone(section(body, "Not included"), body)
        self.assertIsNone(section(body, "Not found"), body)


def section(body, title):
    """The text of one ## section, or None."""
    m = re.search(rf"(?ms)^## {re.escape(title)}\n(.*?)(?=^## |\Z)", body)
    return m.group(1) if m else None


SECRET_NAMES = [".env", "config/.env.local", "keys/server.pem", "tls/site.key", "tls/site.pfx", "id_rsa", "home/id_rsa.pub",
                "credentials.json", "secrets.yaml", "api.token", "credentials/app.py", ".ssh/config.py", "deep/.ssh/notes.md"]


class Secrets(Lab):
    def test_a_file_whose_name_or_folder_looks_like_a_secret_is_listed_and_never_opened(self):
        make(self.root, {name: "TOPSECRET=1\n" for name in SECRET_NAMES})
        make(self.root, {"ok.py": lines(3)})
        opened = []
        real = Path.read_bytes

        def spy(p):
            opened.append(Path(p).name)
            return real(p)
        brief = "ok.py\n" + "".join(f"- {name}\n" for name in SECRET_NAMES)
        with unittest.mock.patch.object(Path, "read_bytes", spy):
            code, rows, err, body = self.build(brief)
        self.assertEqual(code, 0, err)
        self.assertNotIn("TOPSECRET", body)
        self.assertEqual(rows[0]["files"], ["ok.py"])
        skipped = section(body, "Not included")
        for name in SECRET_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`: looks like a secret; not opened", skipped)
                self.assertNotIn(Path(name).name, opened)


MORE_SECRET_NAMES = ["prod.env", ".netrc", ".npmrc", ".pypirc", "cert.p12", "store.jks", "app.keystore", "vault.kdbx",
                     "token.json", "auth/tokens.json", "client_secret_123.json", "service-account-key.json",
                     ".aws/config.py", "deep/.gnupg/notes.md"]


class SecretsReview(Lab):
    """Added in review, 3 Dec 2026: more names a packet must never copy, and prose that is not a file."""

    def test_more_secret_names_and_folders_are_listed_and_never_opened(self):
        make(self.root, {name: "TOPSECRET=1\n" for name in MORE_SECRET_NAMES})
        make(self.root, {"ok.py": lines(3)})
        opened = []
        real = Path.read_bytes

        def spy(p):
            opened.append(Path(p).name)
            return real(p)
        brief = "ok.py\n" + "".join(f"- {name}\n" for name in MORE_SECRET_NAMES)
        with unittest.mock.patch.object(Path, "read_bytes", spy):
            code, rows, err, body = self.build(brief)
        self.assertEqual(code, 0, err)
        self.assertNotIn("TOPSECRET", body)
        self.assertEqual(rows[0]["files"], ["ok.py"])
        skipped = section(body, "Not included")
        for name in MORE_SECRET_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`: looks like a secret; not opened", skipped)
                self.assertNotIn(Path(name).name, opened)

    def test_the_words_secrets_and_credentials_in_prose_are_not_file_mentions(self):
        make(self.root, {"ok.py": lines(3)})
        code, rows, err, body = self.build("Check ok.py:2 for secrets and credentials. No secrets may be logged.\n")
        self.assertEqual(code, 0, err)
        self.assertIsNone(section(body, "Not included"))
        self.assertIsNone(section(body, "Not found"))

    def test_a_secret_file_named_with_its_folder_is_still_listed(self):
        make(self.root, {".aws/credentials": "TOPSECRET=1\n", "ok.py": lines(3)})
        code, rows, err, body = self.build("ok.py and .aws/credentials\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("TOPSECRET", body)
        self.assertIn("`.aws/credentials`: looks like a secret; not opened", section(body, "Not included"))


class ShellLine(Lab):
    """On Windows a packet carries one line on how to write a shell command."""

    def test_a_packet_built_on_windows_says_how_to_write_a_shell_command(self):
        make(self.root, {"ok.py": lines(3)})
        with unittest.mock.patch.object(packet, "on_windows", return_value=True):
            code, rows, err, body = self.build("ok.py:2\n", "--command", "python -m unittest")
        self.assertEqual(code, 0, err)
        head = body.split("\n## ")[0]
        self.assertIn(packet.SHELL_LINE, head + "\n")
        self.assertIn("forward slashes", head)
        self.assertEqual(body.count(packet.SHELL_LINE.strip()), 1)

    def test_elsewhere_the_line_is_left_out(self):
        make(self.root, {"ok.py": lines(3)})
        with unittest.mock.patch.object(packet, "on_windows", return_value=False):
            code, rows, err, body = self.build("ok.py:2\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("forward slashes", body)

    def test_the_line_counts_towards_the_size_limit(self):
        make(self.root, {"big.py": lines(400)})
        with unittest.mock.patch.object(packet, "on_windows", return_value=True):
            code, rows, err, body = self.build("big.py:200\n", "--max-bytes", "1200")
        self.assertEqual(code, 0, err)
        self.assertLessEqual(len(body.encode("utf-8")), 1200)
        self.assertIn("forward slashes", body)


class ByName(Lab):
    def test_one_hit_by_file_name_is_used_and_labelled(self):
        make(self.root, {"tests/test_gaps.py": lines(5)})
        code, rows, err, body = self.build("Port `copy\\tests\\test_gaps.py` into the suite.\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["tests/test_gaps.py"])
        self.assertIn("### `tests/test_gaps.py` lines 1-5 of 5 (found by name; the brief says `copy\\tests\\test_gaps.py`)",
                      body)

    def test_a_file_also_named_by_its_full_path_is_not_labelled_as_found_by_name(self):
        make(self.root, {"pkg/m.py": lines(100)})
        code, rows, err, body = self.build("pkg/m.py:80 and later m.py:5\n", "--span", "2")
        self.assertEqual(code, 0, err)
        self.assertIn("### `pkg/m.py` lines 3-7 of 100\n", body)
        self.assertIn("### `pkg/m.py` lines 78-82 of 100\n", body)
        self.assertNotIn("found by name", body)

    def test_no_hit_or_several_hits_are_listed_as_not_found_and_not_guessed(self):
        make(self.root, {"ok.py": lines(3), "a/util.py": "A UTIL\n", "b/util.py": "B UTIL\n",
                         "credentials/settings.py": "HIDDEN\n"})
        code, rows, err, body = self.build("ok.py, lib/util.py, gone/nowhere.py and conf/settings.py\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["ok.py"])
        self.assertNotIn("UTIL", body)
        self.assertNotIn("HIDDEN", body)
        missing = section(body, "Not found")
        self.assertIn("`lib/util.py`: 2 files have that name: `a/util.py`, `b/util.py`", missing)
        self.assertIn("`gone/nowhere.py`: no file has that name under the root", missing)
        self.assertIn("`conf/settings.py`: no file has that name under the root", missing)


class TestMentions(Lab):
    def setUp(self):
        super().setUp()
        make(self.root, {
            "pkg/spine.py": lines(5),
            "tests/test_spine.py": "import os\nfrom pkg import spine\nQUIET_LINE = 1\n" + "spine.record()\n" * 10,
            "tests/test_other.py": "nothing here\n",
            "web/widget.test.js": "const spine = require('spine');\n",
            "checks/check_spine.py": "spine\n",
        })

    def test_test_files_that_mention_a_named_stem_give_at_most_five_lines_each(self):
        code, rows, err, body = self.build("pkg/spine.py:2\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["tests"], ["tests/test_spine.py", "web/widget.test.js"])
        found = section(body, "Tests that already touch it")
        self.assertIn("### `tests/test_spine.py`", found)
        self.assertRegex(found, r"(?m)^ +2  from pkg import spine$")
        self.assertEqual(found.count("spine.record()"), 4)
        self.assertNotIn("QUIET_LINE", found)
        self.assertNotIn("import os", found)
        self.assertIn("### `web/widget.test.js`", found)
        self.assertNotIn("test_other", body)

    def test_tests_globs_replace_the_defaults(self):
        code, rows, err, body = self.build("pkg/spine.py\n", "--tests", "checks/*.py")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["tests"], ["checks/check_spine.py"])

    def test_a_named_test_file_is_shown_as_code_and_not_again_as_a_mention(self):
        code, rows, err, body = self.build("tests/test_spine.py:2 and pkg/spine.py\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["tests/test_spine.py", "pkg/spine.py"])
        self.assertEqual(rows[0]["tests"], ["web/widget.test.js"])


class FileKinds(Lab):
    def test_a_binary_file_and_a_file_over_a_million_bytes_are_skipped_with_the_reason(self):
        make(self.root, {"ok.py": lines(3), "data/blob.bin": b"GIF89a\x00\x01\x02BINARYMARK",
                         "logs/big.txt": b"BIGMARK " + b"a" * 1_000_000})
        code, rows, err, body = self.build("ok.py, data/blob.bin and logs/big.txt:5\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["files"], ["ok.py"])
        self.assertNotIn("BINARYMARK", body)
        self.assertNotIn("BIGMARK", body)
        skipped = section(body, "Not included")
        self.assertIn("`data/blob.bin`: binary file", skipped)
        self.assertIn("`logs/big.txt:5`: too large (1000008 bytes; the limit is 1000000)", skipped)

    def test_a_very_long_line_is_cut_with_a_note_so_the_rest_still_fits(self):
        make(self.root, {"min.css": "a{}\n" + "b" * 50_000 + "\n" + lines(10)})
        code, rows, err, body = self.build("min.css:2\n", "--max-bytes", "4000")
        self.assertEqual(code, 0, err)
        self.assertEqual(rows[0]["dropped"], [])
        cut = packet.MAX_LINE_CHARS
        self.assertRegex(body, rf"(?m)^    2  b{{{cut}}} \[\.\.\. {50_000 - cut} more characters\]$")
        self.assertRegex(body, r"(?m)^    3  line 1$")

    def test_invalid_utf8_is_replaced_and_the_row_gets_a_warning(self):
        make(self.root, {"bad.py": b"caf\xff = 1\nok = 2\n"})
        code, rows, err, body = self.build("bad.py\n")
        self.assertEqual(code, 0, err)
        self.assertTrue(rows[0]["ok"])
        self.assertIn("caf\N{REPLACEMENT CHARACTER} = 1", body)
        self.assertIn("bad.py", rows[0].get("warning", ""))

    def test_a_byte_order_mark_is_not_shown_as_part_of_line_one(self):
        make(self.root, {"bom.py": "﻿import os\n".encode("utf-8")})
        code, rows, err, body = self.build("bom.py\n")
        self.assertRegex(body, r"(?m)^ +1  import os$")

    def test_a_utf16_brief_is_read_and_a_brief_with_bad_bytes_gets_a_warning(self):
        make(self.root, {"ok.py": lines(3)})
        (self.job / "BLOCK.md").write_bytes("ok.py:2\n".encode("utf-16"))
        code, rows, err = run(["--root", str(self.root), "--brief", str(self.job / "BLOCK.md")])
        self.assertEqual((code, rows[0]["files"]), (0, ["ok.py"]), err)
        self.assertNotIn("warning", rows[0])
        (self.job / "BLOCK.md").write_bytes(b"ok.py:2 caf\xff\n")
        code, rows, err = run(["--root", str(self.root), "--brief", str(self.job / "BLOCK.md")])
        self.assertEqual((code, rows[0]["files"]), (0, ["ok.py"]), err)
        self.assertIn("the brief", rows[0]["warning"])


class InsideTheRoot(Lab):
    def setUp(self):
        super().setUp()
        make(self.tmp, {"outside/job.py": "OUTSIDE SECRET CONTENT\n"})
        make(self.root, {"ok.py": lines(3)})

    def test_an_absolute_path_is_refused_and_its_drive_letter_is_not_a_line(self):
        absolute = str(self.tmp / "outside" / "job.py")
        code, rows, err, body = self.build(f"ok.py and {absolute}:12\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("OUTSIDE", body)
        skipped = section(body, "Not included")
        self.assertIsNotNone(skipped, body)
        self.assertIn(f"`{absolute}:12`: absolute path", skipped)

    def test_a_dotdot_path_that_leaves_the_root_is_refused_and_one_that_stays_is_read(self):
        code, rows, err, body = self.build("../outside/job.py and sub/../ok.py\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("OUTSIDE", body)
        self.assertIn("`../outside/job.py`: outside the root", section(body, "Not included"))
        self.assertEqual(rows[0]["files"], ["ok.py"])

    def test_a_link_or_junction_to_a_folder_outside_the_root_is_refused(self):
        link = self.root / "linked"
        try:
            os.symlink(self.tmp / "outside", link, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("cannot make a symbolic link here")
            import _winapi
            _winapi.CreateJunction(str(self.tmp / "outside"), str(link))
        code, rows, err, body = self.build("ok.py and linked/job.py:1\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("OUTSIDE", body)
        self.assertIn("`linked/job.py:1`: outside the root", section(body, "Not included"))


if __name__ == "__main__":
    unittest.main()
