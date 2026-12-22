# Porch Camera

A subscription-free porch camera page for family. Default access is
tailnet-only (no login/code; Tailscale membership is the auth). An
allowlist SMS-code login for a public page is built and proven, kept
dormant behind `AUTH_MODE=sms`. No vendor app, no monthly fee.

## How it works

Cheap plug-in WiFi pan/tilt camera (RTSP, LAN-only, blocked from the
internet) -> Frigate/go2rtc on a home server -> this app -> HTTPS page
via Tailscale Serve. The camera vendor's app is used once for setup,
then deleted; this page is the only interface.

- **Tailnet mode (default):** `AUTH_MODE=tailnet` serves the page and
  stream with no sign-in; the service binds localhost and is only
  reachable through Tailscale Serve.
- **SMS mode (dormant):** `AUTH_MODE=sms` re-enables the login below.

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

v0.2.0: tailnet-only by default; SMS login proven live Dec 21, 2026,
then retired behind `AUTH_MODE=sms`. Feed stubbed until the camera
arrives. Set `GO2RTC_URL` to proxy the real stream.

## Run

Copy `.env.example` to `porch.env` on the server with real values
(never commit them), then `python3 server.py`. In SMS mode,
`SMS_MODE=dry-run` logs codes instead of texting.
Tests: `python3 -m unittest discover -s tests`.
