import os, socket, subprocess, sys, tempfile, time, unittest
import urllib.error, urllib.request

ROOT = os.path.join(os.path.dirname(__file__), "..")

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

class ServerMode:
    def __init__(self, auth_mode):
        self.port = free_port()
        self.tmp = tempfile.mktemp(suffix=".db")
        env = dict(os.environ, PORCH_HOST="127.0.0.1", PORCH_PORT=str(self.port),
                   PORCH_DB=self.tmp, PORCH_SECRET="test-secret",
                   PORCH_ALLOWLIST="{}", AUTH_MODE=auth_mode,
                   SMS_MODE="dry-run", GO2RTC_URL="")
        self.proc = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "server.py")],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                self.get("/healthz"); break
            except Exception:
                time.sleep(0.1)
    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=2) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    def post(self, path, data=b"phone=6165550100"):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data)
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    def close(self):
        self.proc.terminate(); self.proc.wait(timeout=5)
        if os.path.exists(self.tmp): os.unlink(self.tmp)

class TestServerModes(unittest.TestCase):
    def test_tailnet_mode_no_login(self):
        srv = ServerMode("tailnet")
        try:
            status, body = srv.get("/")
            self.assertEqual(status, 200)
            self.assertIn("no sign-in code needed", body)
            self.assertNotIn("Text me a code", body)
            status, body = srv.get("/stream")  # stub, not 401
            self.assertEqual(status, 503)
            self.assertIn("stub", body)
            status, _ = srv.post("/request-code")  # SMS dormant: no code path
            self.assertEqual(status, 404)
            status, body = srv.get("/healthz")
            self.assertIn('"auth_mode": "tailnet"', body)
            self.assertIn('"sms_mode": "dormant"', body)
            status, _ = srv.get("/admin")  # localhost still allowed
            self.assertEqual(status, 200)
        finally:
            srv.close()

    def test_sms_mode_still_requires_login(self):
        srv = ServerMode("sms")
        try:
            status, body = srv.get("/")
            self.assertEqual(status, 200)
            self.assertIn("Text me a code", body)
            status, _ = srv.get("/stream")
            self.assertEqual(status, 401)
            status, body = srv.get("/healthz")
            self.assertIn('"auth_mode": "sms"', body)
        finally:
            srv.close()

if __name__ == "__main__":
    unittest.main()
