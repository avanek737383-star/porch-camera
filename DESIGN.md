# Porch Camera — Design
Dec 21, 2026.

## Decision update (Dec 23, 2026): SMS portal back, roles + viewer counter
Andrew re-enabled the SMS portal for the family with least-privilege
roles: Dad, Mom, Nathan, Austin, and Andrew's Google Voice number are
view-only; only Andrew's cell profile is admin and may pan the camera
or change settings. That split is enforced server-side on every
control/settings request, so multiple people on the feed cannot fight
over the camera. The page carries a live people counter; tapping it
shows named viewers and viewing-since times, a persistent total visit
count, and a recent-visit log (names/times only). Real phone numbers
stay in the server env file, never in the repo or writeups. The service
remains localhost behind the existing Tailscale Serve route; no new
public endpoint was opened for this change.

## Decision update (Dec 21, 2026, 8:22 PM EST): tailnet-only, SMS dormant
Andrew chose tailnet-only simplicity over the public SMS-login page.
The SMS login was built and proven live Dec 21, 2026 (real code texted,
signed in on his phone), then deliberately retired behind
`AUTH_MODE=sms` in v0.2.0. Default `AUTH_MODE=tailnet`: no login/code,
service binds localhost behind Tailscale Serve
(https://nucwol3-ssd.taile72a68.ts.net:8500/), tailnet membership is the
auth. Tradeoff accepted: Mom/family access means a tailnet invite +
Tailscale install on their devices, instead of a public bookmark + SMS
code. No public endpoint, no Tunnel/DNS, no per-code cost. The SMS
design below is preserved so it can be re-enabled with one env change.
Camera: Tapo C206 ordered via Amazon gift card Dec 21, arrives Wed
Dec 23, 2026; Frigate/go2rtc wiring still to come.

---
## Goal
A bookmarkable page (e.g. porch.<domain>) where allowlisted family members log in with an SMS code and see the live porch feed + recent event clips. Camera is a cheap plug-in WiFi pan/tilt indoor cam (Tapo C200 $21.99 / C207 $24.99, RTSP+ONVIF verified) inside a front window, angled to the side. No doorbell swap, no wall work.

## Architecture
Camera (RTSP, LAN-only, internet-blocked) -> Frigate + go2rtc on NUC (recording, person detection, WebRTC/HLS transcode) -> auth app (small service on NUC) -> public HTTPS endpoint -> Mom's phone browser.

- Camera never touches the internet: block its MAC/IP at router/AdGuard after setup. Vendor app used once for WiFi + RTSP enable, then deleted.
- Frigate >= 0.18.4 (earlier builds had login-bypass CVE). Recordings on ONEFIVE/ONETB, event-based retention.
- Auth app owns: allowlist, code issue/verify, sessions, serving the player page, proxying stream/clips only after auth. Frigate UI itself is never exposed publicly.

## Public endpoint options
1. Cloudflare Tunnel (free, no open ports, hides home IP). CAVEAT: Cloudflare terms restrict serving video/large media through free-plan public hostnames; a family porch stream is small but technically in that bucket. Risk = account warning, not security.
2. Direct reverse proxy (Caddy) + port forward 443 + DDNS. No terms issue; home IP visible; NUC is the edge (keep patched, fail2ban-style rate limits).
3. Cheap VPS relay + WireGuard back to NUC (~$5/mo). Hides home IP, no video-terms issue, extra moving part.
Recommendation: start Cloudflare Tunnel for simplicity; move to VPS relay if terms concern or stream reliability bites. Auth design identical either way.

## SMS login design
- Allowlist only (Mom, Dad, Andrew initially). Non-allowlisted numbers: generic response, NO SMS sent (prevents pumping/cost abuse).
- Code: 6 digits, 10-min expiry, max 5 attempts, hashed at rest, constant-time compare, single use.
- Rate limits: per number (e.g. 3 codes/hour, 10/day), per IP, global daily cap + alert to Andrew.
- Session: HttpOnly Secure SameSite cookie, 30 days, revocable per device from admin view; "sign out everywhere" button.
- Sender: existing Twilio number/infrastructure. Use raw Programmable SMS with our own code logic (~$0.0083 + carrier fees per text) rather than Twilio Verify ($0.05/success + SMS) — allowlist makes Verify's fraud guard unnecessary.
- Audit log: who logged in, when, from where; weekly digest optional.
- Optional later: passkey/WebAuthn after first SMS login for Mom's phone (stronger, fewer texts).

## Costs
- Camera: $21.99 (C200) or $24.99 (C207, starlight color night) one-time. Optional microSD.
- SMS: ~1.3 cents/code all-in; 30-day sessions => a few codes/month => well under $1/month.
- Tunnel/domain: $0 incremental (existing Cloudflare + domain). VPS relay alternative ~$5/month.
- Recording/storage/power: existing NUC + drives.
Total: ~$22-25 once, <$1/month. Vs Ring: camera + $5-10/month forever.

## Security checklist
- [ ] Camera internet-blocked; RTSP credentials unique, LAN-only
- [ ] Frigate/go2rtc bound to localhost/LAN, only auth app proxies
- [ ] Allowlist + rate limits + daily SMS cap + Andrew alert on cap/abuse
- [ ] Codes hashed, expiring, attempt-limited; sessions revocable
- [ ] HTTPS everywhere; HSTS; secure cookie flags
- [ ] Admin (allowlist/session management) tailnet-only, never public
- [ ] Backups of auth DB + config with existing NUC backup routine
- [ ] Update cadence: Frigate, auth app deps, cloudflared/Caddy

## Mom UX
Bookmark/home-screen icon -> tap -> (monthly) type code from texts -> live porch, pan controls, recent clips. No app install, no VPN, no password to remember.

## Open decisions
- Camera: C200 ($21.99) vs C207 ($24.99 starlight)
- Endpoint: Cloudflare Tunnel vs VPS relay vs direct Caddy
- Subdomain name
- Session length (30d proposed), who is on initial allowlist
- Pan/tilt control exposure: view-only vs family can pan (ONVIF PTZ via auth app)
