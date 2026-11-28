"""Regression tests for the 2026-11-28 fixes: one check group per known issue (see SKILL.md)."""
import contextlib, importlib.util, io, json, subprocess, sys, time, tempfile, os
from pathlib import Path
from unittest.mock import patch

def load(p):
    spec = importlib.util.spec_from_file_location("ghb", p); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def cli(b, args, reply):
    out, err = io.StringIO(), io.StringIO()
    with patch.object(b, "find_gh", return_value="gh"), patch.object(b.subprocess, "run", side_effect=reply), \
         patch("time.sleep", lambda s: None), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try: code = b.main(args)
        except SystemExit as e: code = e.code
    return code, out.getvalue(), err.getvalue()

def rows(text):
    text = text.strip()
    try: return json.loads(text)
    except ValueError: return [json.loads(l) for l in text.splitlines() if l.strip()]

def cp(cmd, rc, out=b"", err=b""): return subprocess.CompletedProcess(cmd, rc, out, err)

def p01(b):
    n = {"c": 0}
    def r(cmd, **k):
        n["c"] += 1
        return cp(cmd, 1, b"", b"HTTP 429: API rate limit exceeded") if n["c"] < 3 else cp(cmd, 0, b'{"ok":1}')
    code, out, _ = cli(b, ["user"], r); a = code == 0 and rows(out)[0]["data"] == {"ok": 1} and n["c"] == 3
    m = {"c": 0}
    def r2(cmd, **k): m["c"] += 1; return cp(cmd, 1, b"", b"HTTP 404: Not Found")
    code2, out2, _ = cli(b, ["user"], r2)
    return [("retries a rate limit then succeeds", a), ("does not retry a 404", m["c"] == 1 and code2 == 1)]

def bad(b, v):
    try: b.endpoint(v); return False
    except ValueError: return True

def p02(b):
    return [("refuses %2e%2e", bad(b, "repos/a/b/%2e%2e/c")), ("refuses g%72aphql", bad(b, "g%72aphql")),
            ("refuses %252e%252e", bad(b, "repos/a/%252e%252e/x")), ("keeps a%2Cb query", not bad(b, "repos/a/b/issues?labels=a%2Cb")),
            ("returns original", (not bad(b, "repos/a/b/issues?labels=a%2Cb")) and b.endpoint("repos/a/b/issues?labels=a%2Cb") == "repos/a/b/issues?labels=a%2Cb")]

def p03(b):
    return [(f"refuses {v}", bad(b, v)) for v in ("GraphQL", "GRAPHQL/", "graphql?x=1", "/Graphql")] + [("keeps repos/a/graphql-tools", not bad(b, "repos/a/graphql-tools"))]

def p04(b):
    code, out, _ = cli(b, ["user"], lambda cmd, **k: cp(cmd, -9, b"", b""))
    r = rows(out)[0]; return [("signal -9 -> exit 137", r["exit"] == 137 and not r["ok"]), ("error names the signal", "9" in str(r.get("error", "")) or "KILL" in str(r.get("error", "")).upper())]

def p05(b):
    code, out, err = cli(b, ["user", "--jobs", "2", "repos/a/b"], lambda cmd, **k: cp(cmd, 0, b"1"))
    return [("intermixed positionals accepted", code == 0 and [x["path"] for x in rows(out)] == ["user", "repos/a/b"])]

def p06(b):
    d = tempfile.mkdtemp(); f = Path(d, "l.txt"); f.write_bytes("user\r\nrepos/a/b\r\n".encode("utf-16"))
    code, out, err = cli(b, ["--list-file", str(f)], lambda cmd, **k: cp(cmd, 0, b"1"))
    ok16 = code == 0 and len(rows(out)) == 2
    g = Path(d, "g.txt"); g.write_bytes(b"\xff\xfe\x00\xd8\x00")  # utf-16 BOM + lone surrogate
    code2, out2, err2 = cli(b, ["--list-file", str(g)], lambda cmd, **k: cp(cmd, 0, b"1"))
    return [("utf-16 list file read", ok16), ("undecodable file: clear error naming file", code2 == 2 and "g.txt" in err2)]

def p07(b):
    code, out, _ = cli(b, ["--jq", ".name", "user"], lambda cmd, **k: cp(cmd, 0, b"caf\xff\n"))
    a = code == 0 and rows(out)[0]["ok"]
    code2, out2, _ = cli(b, ["user"], lambda cmd, **k: cp(cmd, 0, b'{"n":"caf\xff"}'))
    return [("jq text with bad bytes stays ok", a), ("json with bad bytes stays ok", code2 == 0 and rows(out2)[0]["ok"] and rows(out2)[0]["data"]["n"].startswith("caf"))]

def p08(b):
    big = json.dumps({"x": "a" * 100}).encode()
    code, out, _ = cli(b, ["--max-bytes", "10", "user"], lambda cmd, **k: cp(cmd, 0, big))
    r = rows(out)[0]
    code2, out2, _ = cli(b, ["user"], lambda cmd, **k: cp(cmd, 0, json.dumps({"x": "a" * 2_000_000}).encode()))
    code3, out3, _ = cli(b, ["--max-bytes", "0", "user"], lambda cmd, **k: cp(cmd, 0, json.dumps({"x": "a" * 2_000_000}).encode()))
    return [("over cap -> failed row with bytes", code == 1 and not r["ok"] and r.get("bytes") == len(big) and r["data"] is None),
            ("default cap 1 MB applies", code2 == 1), ("0 disables cap", code3 == 0)]

def p09(b):
    code, out, _ = cli(b, ["user"], lambda cmd, **k: cp(cmd, 0, b""))
    r = rows(out)[0]
    code2, out2, _ = cli(b, ["--jq", ".x", "user"], lambda cmd, **k: cp(cmd, 0, b"<!DOCTYPE html><html><body>proxy</body></html>"))
    code3, out3, _ = cli(b, ["user"], lambda cmd, **k: cp(cmd, 0, b"  <html>x</html>"))
    return [("empty stays ok with data null", r["ok"] and r["data"] is None), ("html with --jq fails", code2 == 1 and not rows(out2)[0]["ok"]),
            ("html without --jq fails", code3 == 1 and not rows(out3)[0]["ok"])]

def p10(b):
    real_sleep = time.sleep
    def r(cmd, **k):
        if cmd[-1] == "slow": real_sleep(4)
        return cp(cmd, 0, b"1")
    t = time.time()
    out, err = io.StringIO(), io.StringIO()
    with patch.object(b, "find_gh", return_value="gh"), patch.object(b.subprocess, "run", side_effect=r), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try: code = b.main(["--deadline", "1", "fast", "slow"])
        except SystemExit as e: code = e.code
    el = time.time() - t; rs = rows(out.getvalue())
    byp = {x["path"]: x for x in rs} if isinstance(rs, list) else {}
    dl = el < 3.5 and byp.get("slow", {}).get("exit") == 124 and byp.get("fast", {}).get("ok")
    code2, out2, _ = cli(b, ["--jsonl", "a", "b"], lambda cmd, **k: cp(cmd, 0, b"1"))
    lines = [json.loads(l) for l in out2.strip().splitlines()] if out2.strip() else []
    jl = len(lines) == 2 and sorted(l.get("index") for l in lines) == [0, 1]
    return [(f"deadline cuts a hung call ({el:.1f}s)", bool(dl)), ("--jsonl one line per row with index", jl)]

def p11(b):
    seen = []
    def r(cmd, **k): seen.append(cmd); return cp(cmd, 0, b"[1]")
    code, out, _ = cli(b, ["--paginate", "repos/a/b/issues"], r)
    return [("--paginate passed to gh", code == 0 and "--paginate" in seen[0])]



import unittest

script = Path(__file__).resolve().parents[1] / "skills/prefetch/scripts/prefetch.py"
batch = load(script)
NAMES = {"p01": "rate-limit retry", "p02": "percent-encoded path", "p03": "graphql any case", "p04": "signal exit code",
         "p05": "intermixed arguments", "p06": "UTF-16 list file", "p07": "invalid UTF-8 output", "p08": "--max-bytes cap",
         "p09": "empty and HTML output", "p10": "--deadline and --jsonl", "p11": "--paginate"}


class FixTests(unittest.TestCase):
    def test_each_known_issue_stays_fixed(self):
        for key, name in NAMES.items():
            for label, ok in globals()[key](batch):
                with self.subTest(issue=name, check=label):
                    self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()


class LaunchFixTests(unittest.TestCase):
    """Found by the skill-creator live test before launch."""

    def test_list_file_can_give_each_endpoint_its_own_filter(self):
        d = tempfile.mkdtemp(); f = Path(d, "l.txt")
        f.write_text("repos/a/b/commits/x\t.commit.message\nrepos/a/b/pulls/1\t.state\nrepos/a/b\n", encoding="utf-8")
        seen = {}
        def r(cmd, **k):
            seen[cmd[-1]] = cmd[cmd.index("--jq") + 1] if "--jq" in cmd else None
            return cp(cmd, 0, b'"v"\n' if "--jq" in cmd else b'{"x":1}')
        code, out, err = cli(batch, ["--list-file", str(f)], r)
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, {"repos/a/b/commits/x": ".commit.message", "repos/a/b/pulls/1": ".state", "repos/a/b": None})
        self.assertEqual(rows(out)[2]["data"], {"x": 1})

    def test_command_line_jq_is_the_default_for_list_lines_without_one(self):
        d = tempfile.mkdtemp(); f = Path(d, "l.txt"); f.write_text("a\nb\t.y\n", encoding="utf-8")
        seen = {}
        def r(cmd, **k):
            seen[cmd[-1]] = cmd[cmd.index("--jq") + 1]
            return cp(cmd, 0, b"v\n")
        code, out, err = cli(batch, ["--jq", ".x", "--list-file", str(f)], r)
        self.assertEqual((code, seen), (0, {"a": ".x", "b": ".y"}))

    def test_empty_filter_output_is_flagged(self):
        code, out, _ = cli(batch, ["--jq", ".commit.message", "repos/a/b/pulls/1"], lambda cmd, **k: cp(cmd, 0, b"\n"))
        r = rows(out)[0]
        self.assertTrue(r["ok"])
        self.assertIn("filter may not fit", r.get("note", ""))

    def test_first_line_with_paginate_is_refused(self):
        code, out, err = cli(batch, ["--jq", ".title", "--first-line", "--paginate", "repos/a/b/issues"],
                             lambda cmd, **k: cp(cmd, 0, b"t\n"))
        self.assertEqual(code, 2)
        self.assertIn("--paginate", err)

    def test_first_line_needs_a_filter_for_every_endpoint(self):
        d = tempfile.mkdtemp(); f = Path(d, "l.txt"); f.write_text("a\t.x\nb\n", encoding="utf-8")
        code, out, err = cli(batch, ["--first-line", "--list-file", str(f)], lambda cmd, **k: cp(cmd, 0, b"v\n"))
        self.assertEqual(code, 2)
        self.assertIn("every endpoint", err)
