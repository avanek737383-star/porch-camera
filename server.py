#!/usr/bin/env python3
"""Porch Camera page + (stub) live feed.

Config via environment (see .env.example). Real values live in a
server-side env file, never in the repo.

AUTH_MODE=tailnet (default, chosen Dec 21, 2026): no login/code. The
service binds localhost and is only reachable via Tailscale Serve, so
tailnet membership is the authentication. AUTH_MODE=sms re-enables the
allowlist SMS-code login (proven live Dec 21, 2026, now dormant);
SMS_MODE=dry-run then logs codes, SMS_MODE=twilio sends for real via
raw Programmable SMS.

Stream: /stream is a stub until the camera arrives. When Frigate/go2rtc
is up, set GO2RTC_URL and /stream proxies it (gated by AUTH_MODE).
"""
import base64
import html
import json
import os
import urllib.parse
import urllib.request
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from auth import Auth, normalize_phone

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("PORCH_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORCH_PORT", "8134"))
AUTH_MODE = os.environ.get("AUTH_MODE", "tailnet").strip().lower()
if AUTH_MODE not in ("tailnet", "sms"):
    AUTH_MODE = "sms"  # fail closed on a typo
SMS_MODE = os.environ.get("SMS_MODE", "dry-run")
GO2RTC_URL = os.environ.get("GO2RTC_URL", "")
COOKIE = "porch_session"


def load_allowlist():
    raw = os.environ.get("PORCH_ALLOWLIST", "{}")  # {"+1...": "Name"}
    out = {}
    for phone, name in json.loads(raw).items():
        norm = normalize_phone(phone)
        if norm:
            out[norm] = name
    return out


AUTH = Auth(
    os.environ.get("PORCH_DB", os.path.join(BASE, "porch.db")),
    os.environ.get("PORCH_SECRET", "dev-only-change-me"),
    load_allowlist(),
)


def send_sms(to_phone, code):
    body = f"Your porch camera code is {code}. It expires in 10 minutes."
    if SMS_MODE != "twilio":
        print(f"[dry-run SMS] to={to_phone} code={code}", flush=True)
        return True
    sid = os.environ["TWILIO_ACCOUNT_SID"]
    token = os.environ["TWILIO_AUTH_TOKEN"]
    sender = os.environ["TWILIO_FROM"]
    data = urllib.parse.urlencode({"To": to_phone, "From": sender, "Body": body}).encode()
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=data)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode())
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status in (200, 201)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Porch Camera</title>
<style>
body{{font-family:system-ui,sans-serif;margin:0;background:#0b1220;color:#e8eef7;
display:flex;min-height:100vh;align-items:center;justify-content:center}}
.card{{background:#131d31;padding:2rem;border-radius:16px;max-width:22rem;width:92%}}
h1{{font-size:1.4rem;margin:0 0 .5rem}} p{{color:#9fb2cc;line-height:1.5}}
input{{width:100%;box-sizing:border-box;padding:.8rem;font-size:1.1rem;border-radius:10px;
border:1px solid #2b3c5c;background:#0b1220;color:#fff;margin:.5rem 0}}
button{{width:100%;padding:.8rem;font-size:1.05rem;border:0;border-radius:10px;
background:#2563eb;color:#fff;cursor:pointer}}
.msg{{color:#fbbf24}} .stub{{background:#0b1220;border:1px dashed #2b3c5c;border-radius:12px;
padding:3rem 1rem;text-align:center;color:#9fb2cc}}
a{{color:#93c5fd}}
</style></head><body><div class="card">{body}</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, ctype="text/html; charset=utf-8", extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _ip(self):
        # Behind Tailscale Serve / tunnel the peer is local; trust XFF only
        # when explicitly enabled (public endpoint sets it).
        if os.environ.get("PORCH_TRUST_XFF") == "1":
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                return xff.split(",")[0].strip()
        return self.client_address[0]

    def _user(self):
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        morsel = jar.get(COOKIE)
        return AUTH.session_user(morsel.value if morsel else None)

    def _form(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode()
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/healthz":
            try:
                version = open(os.path.join(BASE, "VERSION")).read().strip()
            except OSError:
                version = "unknown"
            return self._send(200, json.dumps(
                {"ok": True, "version": version, "auth_mode": AUTH_MODE,
                 "sms_mode": SMS_MODE if AUTH_MODE == "sms" else "dormant",
                 "stream": "go2rtc" if GO2RTC_URL else "stub"}), "application/json")
        if path == "/":
            if AUTH_MODE == "tailnet":
                body = ("<h1>Porch Camera</h1><p>Tailnet access — "
                        "no sign-in code needed.</p>"
                        "<div class='stub'>Live feed coming soon — camera not installed yet.</div>")
                return self._send(200, PAGE.format(body=body))
            user = self._user()
            if user:
                body = (f"<h1>Porch Camera</h1><p>Hi {html.escape(user['name'])}.</p>"
                        "<div class='stub'>Live feed coming soon — camera not installed yet.</div>"
                        "<p><a href='/logout'>Sign out</a></p>")
            else:
                body = ("<h1>Porch Camera</h1><p>Enter your phone number and we'll "
                        "text you a sign-in code.</p>"
                        "<form method='post' action='/request-code'>"
                        "<input name='phone' type='tel' autocomplete='tel' "
                        "placeholder='(616) 555-0100' required>"
                        "<button>Text me a code</button></form>")
            return self._send(200, PAGE.format(body=body))
        if path == "/stream":
            if AUTH_MODE != "tailnet" and not self._user():
                return self._send(401, "login required", "text/plain")
            if not GO2RTC_URL:
                return self._send(503, "camera not installed yet (stub)", "text/plain")
            try:
                with urllib.request.urlopen(GO2RTC_URL, timeout=10) as resp:
                    return self._send(200, resp.read(),
                                      resp.headers.get("Content-Type", "application/octet-stream"))
            except Exception as exc:  # noqa: BLE001
                return self._send(502, f"stream unavailable: {exc}", "text/plain")
        if path == "/logout":
            jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
            morsel = jar.get(COOKIE)
            AUTH.revoke(morsel.value if morsel else None)
            return self._send(302, "", extra={
                "Location": "/",
                "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
        if path == "/admin":
            # Tailnet/local only: the public endpoint must not route /admin.
            if not (self.client_address[0].startswith(("127.", "100."))):
                return self._send(403, "admin is local-only", "text/plain")
            sessions = AUTH.list_sessions()
            events = AUTH.recent_events(50)
            rows = "".join(
                f"<li>{html.escape(s['name'])} — {html.escape(s['ip'] or '')}</li>"
                for s in sessions) or "<li>none</li>"
            ev = "".join(
                f"<li>{html.escape(e['kind'])} {html.escape(e['phone'] or '')} "
                f"{html.escape(e['detail'] or '')}</li>" for e in events)
            return self._send(200, PAGE.format(
                body=f"<h1>Admin</h1><p>Active sessions:</p><ul>{rows}</ul>"
                     f"<p>Recent events:</p><ul>{ev}</ul>"))
        return self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?")[0]
        if AUTH_MODE == "tailnet" and path in ("/request-code", "/verify"):
            return self._send(404, "SMS login disabled (tailnet mode)", "text/plain")
        form = self._form()
        if path == "/request-code":
            phone = form.get("phone", "")
            status, code = AUTH.request_code(phone, self._ip())
            if status == "ok":
                try:
                    send_sms(normalize_phone(phone), code)
                except Exception as exc:  # noqa: BLE001
                    AUTH.audit("sms_send_failed", normalize_phone(phone), self._ip(), str(exc))
            # Generic response either way: never reveal allowlist membership.
            body = ("<h1>Check your texts</h1><p>If that number is on the list, "
                    "a code is on its way.</p>"
                    "<form method='post' action='/verify'>"
                    f"<input name='phone' type='tel' value='{html.escape(phone)}' required>"
                    "<input name='code' inputmode='numeric' autocomplete='one-time-code' "
                    "placeholder='6-digit code' required>"
                    "<button>Sign in</button></form>")
            return self._send(200, PAGE.format(body=body))
        if path == "/verify":
            token = AUTH.verify_code(form.get("phone", ""), form.get("code", ""),
                                     self._ip(), self.headers.get("User-Agent", ""))
            if not token:
                body = ("<h1>That code didn't work</h1><p class='msg'>It may have "
                        "expired or been mistyped.</p><p><a href='/'>Try again</a></p>")
                return self._send(401, PAGE.format(body=body))
            cookie = (f"{COOKIE}={token}; Path=/; Max-Age={30*86400}; "
                      "HttpOnly; Secure; SameSite=Lax")
            return self._send(302, "", extra={"Location": "/", "Set-Cookie": cookie})
        return self._send(404, "not found", "text/plain")


if __name__ == "__main__":
    sms_note = SMS_MODE if AUTH_MODE == "sms" else "dormant (tailnet mode)"
    print(f"porch-camera on {HOST}:{PORT} auth_mode={AUTH_MODE} sms_mode={sms_note}",
          flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
