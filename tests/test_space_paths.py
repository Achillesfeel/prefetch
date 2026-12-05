"""bridge.py and holder.py must take paths with a space in them: a home folder on Windows often has one.

The bridge is run as the page says, with an index folder and a file path that both hold a space, against a small
stand-in holder that records what it was asked. The holder is checked without a model: it must read a file under
a root with a space, and `keep` must hand each path on whole to the holder it starts.
"""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "prefetch" / "scripts"
BRIDGE = SCRIPTS / "bridge.py"
sys.path.insert(0, str(SCRIPTS))
try:
    import holder
except ImportError:                              # numpy missing on this machine
    holder = None

ASKED = []


class StandIn(BaseHTTPRequestHandler):
    def do_POST(self):
        ASKED.append((self.path, json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")))
        body = json.dumps({"confirmed": True, "on_that_exact_line": True, "note": "ok", "lines": [[2, 'y = "two words"']]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class BridgeSpaceTests(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.index = Path(self.tmp.name, "an index folder")
        self.index.mkdir()
        (self.index / "LIVE.json").write_text(json.dumps({"port": self.server.server_port, "token": "t"}), encoding="utf-8")
        ASKED.clear()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_confirm_with_a_space_in_the_index_and_in_the_file(self):
        r = subprocess.run([sys.executable, "-I", "-B", str(BRIDGE), str(self.index), "confirm", "sub dir/my file.py", "2", "two words"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        out = r.stdout.decode("utf-8")
        self.assertEqual(r.returncode, 0, out + r.stderr.decode("utf-8", "replace"))
        self.assertTrue(out.startswith("CONFIRMED on that exact line"), out)
        self.assertEqual(ASKED, [("/confirm", {"path": "sub dir/my file.py", "line": 2, "quote": "two words"})])

    def test_the_index_named_by_the_variable_may_hold_a_space(self):
        env = {**__import__("os").environ, "PREFETCH_LIVE": str(self.index)}
        r = subprocess.run([sys.executable, "-B", str(BRIDGE), "confirm", "sub dir/my file.py", "2", "two words"],
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL, env=env)
        self.assertEqual(r.returncode, 0, r.stdout.decode("utf-8", "replace"))
        self.assertEqual(ASKED[0][1]["path"], "sub dir/my file.py")


@unittest.skipIf(holder is None, "holder needs numpy")
class HolderSpaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name, "a root folder")
        (self.root / "sub dir").mkdir(parents=True)
        (self.root / "sub dir" / "my file.py").write_text('x = 1\ny = "two words"\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_file_under_a_root_with_a_space_is_read(self):
        held = holder.Held.__new__(holder.Held)
        held.root, held.files, reads = self.root, {}, []
        held._reindex = lambda rels: reads.extend(rels) or 0
        ok, note = held.current("sub dir/my file.py")
        self.assertTrue(ok, note)
        self.assertEqual(reads, ["sub dir/my file.py"])

    def test_keep_hands_each_path_on_whole(self):
        index, model = str(Path(self.tmp.name, "an index")), str(Path(self.tmp.name, "a model"))
        seen = []

        def fake_run(cmd, *a, **k):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)

        argv = ["holder.py", "keep", str(self.root), index, "--model", model, "--every", "0"]
        with mock.patch.object(sys, "argv", argv), mock.patch("subprocess.run", fake_run), mock.patch("builtins.print"):
            holder.main()
        self.assertEqual(seen[0][3:], ["start", str(self.root), index, "--model", model, "--every", "0"])


if __name__ == "__main__":
    unittest.main()
