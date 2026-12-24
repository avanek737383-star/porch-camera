import json, os, socket, subprocess, sys, tempfile, time, unittest
import urllib.error, urllib.request

ROOT = os.path.join(os.path.dirname(__file__), "..")

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

class ServerMode:
    def __init__(self, auth_mode, allowlist="{}", db=None):
        self.port = free_port()
        self.tmp = db or tempfile.mktemp(suffix=".db")
        env = dict(os.environ, PORCH_HOST="127.0.0.1", PORCH_PORT=str(self.port),
                   PORCH_DB=self.tmp, PORCH_SECRET="test-secret",
                   PORCH_ALLOWLIST=allowlist, AUTH_MODE=auth_mode,
                   SMS_MODE="dry-run", GO2RTC_URL="", PORCH_CONTROL_URL="")
        self.proc = subprocess.Popen(
            [sys.executable, os.path.join(ROOT, "server.py")],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(50):
            try:
                self.get("/healthz"); break
            except Exception:
                time.sleep(0.1)
    def get(self, path, token=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token: req.add_header("Cookie", f"porch_session={token}")
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    def post(self, path, data=b"phone=6165550100", token=None, ctype=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data)
        if token: req.add_header("Cookie", f"porch_session={token}")
        if ctype: req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    def post_json(self, path, obj, token=None):
        return self.post(path, json.dumps(obj).encode(), token, "application/json")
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

    def test_sms_roles_presence_and_least_privilege(self):
        sys.path.insert(0, ROOT)
        from auth import Auth
        allow = {"+16165550100": {"name": "Dad", "role": "viewer"},
                 "+16165550101": {"name": "Andrew", "role": "admin"}}
        db = tempfile.mktemp(suffix=".db")
        seed = Auth(db, "test-secret", allow)
        tokens = {}
        for phone, key in (("6165550100", "dad"), ("6165550101", "admin")):
            _, code = seed.request_code(phone, "127.0.0.1")
            tokens[key] = seed.verify_code(phone, code, "127.0.0.1", "test")
        seed.db.close()
        srv = ServerMode("sms", json.dumps(allow), db=db)
        try:
            # Unauthenticated: no viewers, no presence, no control.
            self.assertEqual(srv.get("/api/viewers")[0], 401)
            self.assertEqual(srv.post_json("/api/presence", {})[0], 401)
            self.assertEqual(srv.post_json("/api/control", {"action": "pan_left"})[0], 401)
            # Viewer page: people counter/panel, view-only, no controls rendered.
            status, body = srv.get("/", tokens["dad"])
            self.assertEqual(status, 200)
            self.assertIn("👥", body); self.assertIn("View only", body)
            self.assertIn("Total visits", body)
            self.assertNotIn("data-action", body)
            self.assertNotIn("6165550100", body)
            # Viewer is denied by the server, not just by hidden buttons.
            self.assertEqual(srv.post_json("/api/control", {"action": "pan_left"}, tokens["dad"])[0], 403)
            self.assertEqual(srv.post_json("/api/settings", {"night_mode": "on"}, tokens["dad"])[0], 403)
            self.assertEqual(srv.get("/api/settings", tokens["dad"])[0], 403)
            # Presence: Dad counts once; snapshot names him, never his number.
            status, body = srv.post_json("/api/presence", {}, tokens["dad"])
            snap = json.loads(body)
            self.assertEqual((status, snap["active_count"], snap["total_visits"]), (200, 1, 1))
            self.assertEqual(snap["viewers"][0]["name"], "Dad")
            self.assertNotIn("6165550100", body)
            # Admin page has controls; settings save; control is honest 503 stub.
            status, body = srv.get("/", tokens["admin"])
            self.assertIn("data-action", body); self.assertIn("Admin", body)
            status, body = srv.post_json("/api/settings", {"night_mode": "off"}, tokens["admin"])
            self.assertEqual(status, 200); self.assertIn('"night_mode": "off"', body)
            status, body = srv.post_json("/api/control", {"action": "pan_left"}, tokens["admin"])
            self.assertEqual(status, 503); self.assertIn("nothing moved", body)
            status, body = srv.get("/healthz")
            self.assertIn('"viewers": 1', body); self.assertIn('"admins": 1', body)
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
