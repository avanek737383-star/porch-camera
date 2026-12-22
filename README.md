# Porch Camera

A subscription-free porch camera page for family: sign in with a texted
code, see the live feed. No vendor app, no VPN install, no monthly fee.

## How it works

Cheap plug-in WiFi pan/tilt camera (RTSP, LAN-only, blocked from the
internet) -> Frigate/go2rtc on a home server -> this auth app -> HTTPS
page. The camera vendor's app is used once for setup, then deleted; this
page is the only interface.

- **Allowlist-only login:** only pre-approved phone numbers can request a
  code. Anyone else gets a generic response and no text is sent, which
  prevents SMS-pumping abuse.
- **Codes:** 6 digits, 10-minute expiry, 5 attempts, stored hashed
  (HMAC-SHA256), single use.
- **Rate limits:** per number (3/hour, 10/day), per IP, and a global
  daily cap.
- **Sessions:** 30-day HttpOnly Secure SameSite cookie, revocable.
- **Audit log:** logins, code requests, and failures are recorded.
- **Admin** (`/admin`) is local/tailnet-only and must never be routed by
  the public endpoint.

SMS is sent with raw Twilio Programmable SMS (not Verify): with an
allowlist, Verify's fraud guard adds cost without adding safety. A few
codes a month costs well under $1/month.

## Status

v0.1.0 prototype: login flow complete, feed stubbed until the camera
arrives. Set `GO2RTC_URL` to proxy the real stream (auth required).

## Run

Copy `.env.example` to `porch.env` on the server with real values
(never commit them), then `python3 server.py`. `SMS_MODE=dry-run`
logs codes instead of texting. Tests: `python3 -m unittest discover -s tests`.
