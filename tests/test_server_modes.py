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
                   SMS_MODE="dry-run", GO2RTC_URL="", PORCH_CONTROL_URL="",
                   PORCH_TAILNET_TOKEN_FILE=self.tmp + ".tailnet")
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
    def get_full(self, path, headers=None, token=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token: req.add_header("Cookie", f"porch_session={token}")
        for k, v in (headers or {}).items(): req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)
    def post(self, path, data=b"phone=6165550100", token=None, ctype=None, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data)
        if token: req.add_header("Cookie", f"porch_session={token}")
        if ctype: req.add_header("Content-Type", ctype)
        for k, v in (headers or {}).items(): req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=2) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    def post_json(self, path, obj, token=None, headers=None):
        return self.post(path, json.dumps(obj).encode(), token, "application/json", headers)
    def close(self):
        self.proc.terminate(); self.proc.wait(timeout=5)
        if os.path.exists(self.tmp): os.unlink(self.tmp)

class TestServerModes(unittest.TestCase):
    def test_tailnet_mode_no_login(self):
        srv = ServerMode("tailnet")
        try:
            status, body = srv.get("/")
            self.assertEqual(status, 200)
            self.assertNotIn("Text me a code", body)
            status, body = srv.get("/stream")  # stub, not 401
            self.assertEqual(status, 503)
            self.assertIn("stub", body)
            # Tailnet route needs no SMS verification at all.
            status, body = srv.post("/request-code")  # 302 to / followed
            self.assertEqual(status, 200)
            self.assertNotIn("Check your texts", body)
            # Public route in tailnet mode: SMS path disabled, login page.
            funnel = {"Tailscale-Funnel-Request": "?1"}
            status, body, _ = srv.get_full("/", funnel)
            self.assertIn("Text me a code", body)
            self.assertEqual(srv.post("/request-code", headers=funnel)[0], 404)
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
            # Tailnet route: no SMS, straight in as admin.
            status, body = srv.get("/")
            self.assertEqual(status, 200)
            self.assertNotIn("Text me a code", body)
            # Public route: login required for stream.
            funnel0 = {"Tailscale-Funnel-Request": "?1"}
            self.assertEqual(srv.get_full("/stream", funnel0)[0], 401)
            status, body = srv.get("/healthz")
            self.assertIn('"auth_mode": "sms"', body)
            # Public Funnel traffic: minimal health, no admin page, and
            # the login page carries the security headers.
            funnel = {"Tailscale-Funnel-Request": "?1",
                      "X-Forwarded-For": "203.0.113.9"}
            status, body, _ = srv.get_full("/healthz", funnel)
            self.assertEqual(json.loads(body), {"ok": True})
            self.assertEqual(srv.get_full("/admin", funnel)[0], 403)
            self.assertEqual(srv.get("/admin")[0], 200)  # tailnet = admin
            status, body, headers = srv.get_full("/", funnel)
            self.assertEqual(status, 200)
            self.assertIn("Text me a code", body)
            self.assertIn("frame-ancestors 'self'", headers["Content-Security-Policy"])
            self.assertIn(":8462", headers["Content-Security-Policy"])
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertIn("microphone=()", headers["Permissions-Policy"])
            self.assertIn("max-age=", headers["Strict-Transport-Security"])
            self.assertNotIn("X-Frame-Options", headers)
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
            # Public unauthenticated: no viewers, no presence, no control.
            funnel = {"Tailscale-Funnel-Request": "?1",
                      "X-Forwarded-For": "203.0.113.9"}
            self.assertEqual(srv.get_full("/api/viewers", funnel)[0], 401)
            self.assertEqual(srv.post_json("/api/presence", {}, headers=funnel)[0], 401)
            self.assertEqual(srv.post_json("/api/control", {"action": "pan_left"}, headers=funnel)[0], 401)
            # Viewer page: people counter/panel, view-only, no controls rendered.
            status, body, _ = srv.get_full("/", funnel, tokens["dad"])
            self.assertEqual(status, 200)
            self.assertIn("👥", body); self.assertIn("View only", body)
            self.assertIn("Total visits", body); self.assertIn("Sign out", body)
            self.assertNotIn("data-action", body)
            self.assertNotIn("6165550100", body)
            # Viewer is denied by the server, not just by hidden buttons.
            self.assertEqual(srv.post_json("/api/control", {"action": "pan_left"}, tokens["dad"], funnel)[0], 403)
            self.assertEqual(srv.post_json("/api/settings", {"night_mode": "on"}, tokens["dad"], funnel)[0], 403)
            self.assertEqual(srv.get_full("/api/settings", funnel, tokens["dad"])[0], 403)
            # Presence: Dad counts once; snapshot names him, never his number.
            status, body = srv.post_json("/api/presence", {}, tokens["dad"], funnel)
            snap = json.loads(body)
            self.assertEqual((status, snap["active_count"], snap["total_visits"]), (200, 1, 1))
            self.assertEqual(snap["viewers"][0]["name"], "Dad")
            self.assertNotIn("6165550100", body)
            # Admin page has controls; settings save; control is honest 503 stub.
            status, body = srv.get("/", tokens["admin"])
            self.assertIn("data-action", body); self.assertNotIn("Admin — can pan", body); self.assertNotIn("Sign out", body); self.assertNotIn("Hi Andrew.", body); self.assertIn("padding:5.25rem", body)
            status, body = srv.post_json("/api/settings", {"night_mode": "off"}, tokens["admin"])
            self.assertEqual(status, 200); self.assertIn('"night_mode": "off"', body)
            status, body = srv.post_json("/api/control", {"action": "pan_left"}, tokens["admin"])
            self.assertEqual(status, 503); self.assertIn("nothing moved", body)
            # Admin profile is excluded from the public route entirely:
            # even a valid admin session cookie gets the login page, and
            # control/settings are refused server-side.
            status, body, _ = srv.get_full("/", funnel, tokens["admin"])
            self.assertEqual(status, 200)
            self.assertIn("Text me a code", body)
            self.assertNotIn("data-action", body)
            # Requesting a code for the admin number publicly: generic
            # response, no code sent (dry-run would still answer generic).
            status, body = srv.post("/request-code", b"phone=6165550101",
                                    headers=funnel)
            self.assertEqual(status, 200)
            self.assertIn("If that number is on the list", body)
            self.assertEqual(srv.post_json("/api/control", {"action": "pan_left"},
                                           tokens["admin"], funnel)[0], 401)
            self.assertEqual(srv.post_json("/api/settings", {"night_mode": "on"},
                                           tokens["admin"], funnel)[0], 401)
            self.assertEqual(srv.get_full("/api/settings", funnel,
                                          tokens["admin"])[0], 401)
            self.assertEqual(srv.get_full("/admin", funnel, tokens["admin"])[0], 403)
            status, body = srv.get("/healthz")
            self.assertIn('"viewers": 1', body); self.assertIn('"admins": 1', body)
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
