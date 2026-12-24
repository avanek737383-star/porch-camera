#!/usr/bin/env python3
"""Localhost-only ONVIF PTZ bridge for the porch camera.

Reads the camera account from ../go2rtc/camera.env (mode 600) at request
time so password rotation needs no restart. Credentials are never logged
or returned. The portal enforces tailnet-admin-only before forwarding;
this bridge additionally binds 127.0.0.1 only.
"""
import base64
import hashlib
import json
import os
import secrets
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
CRED_FILE = os.path.join(BASE, "..", "go2rtc", "camera.env")
HOST = os.environ.get("PORCH_PTZ_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORCH_PTZ_PORT", "8137"))
ACTIONS = {
    "pan_left": (-0.35, 0.0, 0.0),
    "pan_right": (0.35, 0.0, 0.0),
    "pan_up": (0.0, 0.35, 0.0),
    "pan_down": (0.0, -0.35, 0.0),
    "zoom_in": (0.0, 0.0, 0.35),
    "zoom_out": (0.0, 0.0, -0.35),
}
_profile_token = None


def read_credentials():
    creds = {}
    with open(CRED_FILE) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                creds[key.strip()] = value.strip().strip("'\"")
    if not creds.get("CAMERA_PASSWORD") or creds["CAMERA_PASSWORD"] == "REPLACE_ME":
        raise RuntimeError("camera credential not filled in")
    return creds


def security_header(user, password):
    nonce = secrets.token_bytes(16)
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(
        hashlib.sha1(nonce + created.encode() + password.encode()).digest()
    ).decode()
    return f"""<wsse:Security s:mustUnderstand="1">
<wsse:UsernameToken><wsse:Username>{user}</wsse:Username>
<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest}</wsse:Password>
<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">{base64.b64encode(nonce).decode()}</wsse:Nonce>
<wsu:Created>{created}</wsu:Created></wsse:UsernameToken></wsse:Security>"""


def soap(creds, path, body):
    host = creds.get("CAMERA_HOST", "192.168.0.245")
    user = creds.get("CAMERA_USER", "avanek")
    envelope = f"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
 xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
 xmlns:tds="http://www.onvif.org/ver10/device/wsdl"
 xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
 xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"
 xmlns:tt="http://www.onvif.org/ver10/schema">
<s:Header>{security_header(user, creds['CAMERA_PASSWORD'])}</s:Header>
<s:Body>{body}</s:Body></s:Envelope>"""
    req = urllib.request.Request(
        f"http://{host}:2020{path}", data=envelope.encode(),
        headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        data = exc.read()
        if b"Fault" not in data:
            raise RuntimeError(f"camera ONVIF HTTP {exc.code}") from None
    root = ET.fromstring(data)
    fault = root.find(".//{http://www.w3.org/2003/05/soap-envelope}Fault")
    if fault is not None:
        texts = [e.text for e in fault.iter() if e.text and e.text.strip()]
        raise RuntimeError("camera ONVIF fault: " + " ".join(texts)[:240])
    return root


def profile_token(creds):
    global _profile_token
    if _profile_token:
        return _profile_token
    root = soap(creds, "/onvif/device_service", "<trt:GetProfiles/>")
    for elem in root.iter():
        if elem.tag.endswith("}Profiles") and elem.get("token"):
            _profile_token = elem.get("token")
            return _profile_token
    raise RuntimeError("camera returned no ONVIF media profile")


def do_action(action):
    creds = read_credentials()
    token = profile_token(creds)
    if action == "pan_home":
        # Tapo reports HomeSupported=false; absolute center is home.
        body = f"""<tptz:AbsoluteMove><tptz:ProfileToken>{token}</tptz:ProfileToken>
<tptz:Position><tt:PanTilt x="0" y="0"/></tptz:Position>
<tptz:Speed><tt:PanTilt x="0.5" y="0.5"/></tptz:Speed></tptz:AbsoluteMove>"""
    elif action in ("zoom_in", "zoom_out"):
        raise RuntimeError("this camera has no ONVIF zoom; pinch the video instead")
    elif action in ACTIONS:
        x, y, z = ACTIONS[action]
        body = f"""<tptz:ContinuousMove><tptz:ProfileToken>{token}</tptz:ProfileToken>
<tptz:Velocity><tt:PanTilt x="{x}" y="{y}"/></tptz:Velocity>
<tptz:Timeout>PT1S</tptz:Timeout></tptz:ContinuousMove>"""
    else:
        raise ValueError("unknown action")
    last = None
    for path in ("/onvif/service", "/onvif/device_service"):
        try:
            soap(creds, path, body)
            return
        except Exception as exc:  # try alternate service path
            last = exc
    raise RuntimeError(str(last)[:240])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            try:
                read_credentials()
                return self._json(200, {"ok": True, "ptz": "onvif"})
            except Exception as exc:
                return self._json(503, {"ok": False, "error": str(exc)})
        return self._json(404, {"ok": False})

    def do_POST(self):
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 4096)
            action = json.loads(self.rfile.read(length) or b"{}").get("action", "")
            do_action(action)
            return self._json(200, {"ok": True, "action": action})
        except ValueError:
            return self._json(400, {"ok": False, "error": "unknown action"})
        except Exception as exc:
            return self._json(502, {"ok": False, "error": str(exc)[:240]})


if __name__ == "__main__":
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
