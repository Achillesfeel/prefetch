"""bridge.py must print any character, run as the page says (`python -I -B bridge.py ...`) with its output in a pipe.

-I makes Python ignore PYTHONUTF8 and PYTHONIOENCODING, so on Windows a pipe gets the ANSI code page (cp1252).
An arrow or a long dash in a held line then raised UnicodeEncodeError, a kind of ValueError, which the bridge
read as bad usage: it printed "CONFIRMED", then its usage text, and exited 2.

A small stand-in holder answers on 127.0.0.1 with lines that hold such characters. Each command must exit 0
and write UTF-8.
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1] / "skills" / "prefetch" / "scripts" / "bridge.py"
TEXT = "go here → then there — done"
ANSWERS = {
    "/confirm": {"confirmed": True, "on_that_exact_line": True, "note": "ok", "lines": [[3, TEXT]]},
    "/lines": {"note": "ok", "lines": [[3, TEXT]]},
    "/find": {"places_in_all": 1, "shown": [{"path": "a.md", "line": 3, "text": TEXT, "identical_places": 1}]},
    "/ask": {"packet": "# packet\n" + TEXT + "\n"},
    "/copies": {"path": "a.md", "copies": [TEXT]},
}


class Holder(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path not in ANSWERS:
            body = ("refused: " + TEXT).encode("utf-8")
            self.send_response(403)
        else:
            body = json.dumps(ANSWERS[self.path], ensure_ascii=False).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class BridgeOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Holder)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.tmp = tempfile.TemporaryDirectory()
        Path(cls.tmp.name, "LIVE.json").write_text(json.dumps({"port": cls.server.server_port, "token": "t"}), encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def run_bridge(self, *args):
        r = subprocess.run([sys.executable, "-I", "-B", str(BRIDGE), self.tmp.name, *args],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8", "replace")

    def check(self, *args):
        code, out, err = self.run_bridge(*args)
        self.assertEqual(code, 0, f"exit {code}\nstdout:\n{out}\nstderr:\n{err}")
        self.assertIn("→", out)
        self.assertIn("—", out)
        self.assertNotIn("bridge.py INDEX status", out)   # the usage text
        return out

    def test_confirm_prints_an_arrow_and_a_long_dash(self):
        out = self.check("confirm", "a.md", "3", "go here")
        self.assertTrue(out.startswith("CONFIRMED on that exact line"))

    def test_lines(self):
        self.check("lines", "a.md", "3", "3")

    def test_find(self):
        self.check("find", "go here")

    def test_ask(self):
        self.check("ask", "where does it go")

    def test_copies(self):
        # copies prints JSON, which escapes the characters; it must still exit 0 and keep them.
        code, out, err = self.run_bridge("copies", "a.md")
        self.assertEqual(code, 0, f"exit {code}\nstdout:\n{out}\nstderr:\n{err}")
        self.assertEqual(json.loads(out)["copies"], [TEXT])

    def test_a_refusal_holding_an_arrow_is_printed(self):
        # The stand-in refuses /stop with 403 and an arrow in its text: exit 4, the text printed whole.
        code, out, err = self.run_bridge("stop")
        self.assertEqual(code, 4, f"stdout:\n{out}\nstderr:\n{err}")
        self.assertIn(TEXT, out)

    def test_a_bad_line_number_is_still_bad_usage(self):
        code, out, _ = self.run_bridge("lines", "a.md", "x", "3")
        self.assertEqual(code, 2)
        self.assertIn("bridge.py INDEX status", out)


if __name__ == "__main__":
    unittest.main()
