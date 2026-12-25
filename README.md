# Porch Camera

## v0.4.5 (Dec 24, 2026)

Admin +/- Zoom buttons actually zoom now. The Tapo C206 has no
optical/ONVIF zoom, so the buttons used to only report that error.
They now drive digital zoom on the video itself (1x-4x in 1.5x
steps, clipped to the feed frame): drag the zoomed video to look
around, double-click toggles 1x/2x, and Home resets to 1x along
with recentering the camera. Pan/tilt/home still go to the camera
over ONVIF as before.

## v0.4.4 (Dec 24, 2026)

Mobile portrait header clears the Service Launcher Awake/X pills:
the signed-in page reserves the full floating pill row at the top,
so the title and viewer-count button are no longer covered.
Landscape keeps its right-side pill reserve from v0.4.3.

A subscription-free porch camera page for family. Access is an
allowlist SMS-code login with least-privilege roles: family members are
view-only, and only the admin profile may pan the camera or change
settings. No vendor app, no monthly fee.

## How it works

Cheap plug-in WiFi pan/tilt camera (RTSP, LAN-only, blocked from the
internet) -> Frigate/go2rtc on a home server -> this app -> HTTPS page
via Tailscale Serve. The camera vendor's app is used once for setup,
then deleted; this page is the only interface.

- **Allowlist-only login:** only pre-approved phone numbers can request
  a code. Anyone else gets a generic response and no text is sent,
  which prevents SMS-pumping abuse. Real numbers live only in the
  server-side env file, never in this repo.
- **Roles / least privilege:** a plain name in the allowlist is a
  viewer. Only an explicit `{"role": "admin"}` profile can use
  `/api/control` (pan/zoom) or read/write `/api/settings`; viewers get
  a server-side 403 even if they craft the request by hand. Hiding the
  buttons is presentation, not the security boundary. Removing a
  number from the allowlist kills its existing sessions immediately.
- **Who is viewing:** the people button shows a live viewer counter.
  Tapping it lists named viewers and how long each has been viewing,
  plus a persistent ticketing-style total of viewing visits and a
  recent-visit log (names and times only, never phone numbers). A
  visit is one continuous viewing stretch; returning after a silence
  gap counts as a new visit.
- **Codes:** 6 digits, 10-minute expiry, 5 attempts, stored hashed
  (HMAC-SHA256), single use.
- **Rate limits:** per number (3/hour, 10/day), per IP, and a global
  daily cap.
- **Sessions:** 30-day HttpOnly Secure SameSite cookie, revocable.
- **Audit log:** logins, code requests, failures, visits, denied
  viewer control attempts, and admin control/settings actions.
- **Admin page** (`/admin`) is local/tailnet-only and must never be
  routed by a public endpoint. Phone numbers there are masked.
- **Tailnet mode:** `AUTH_MODE=tailnet` still exists (no sign-in,
  Tailscale membership is the auth), but the deployed family portal
  runs `AUTH_MODE=sms` so identity, roles, and the viewer counter work
  per person instead of per network.

SMS is sent with raw Twilio Programmable SMS (not Verify): with an
allowlist, Verify's fraud guard adds cost without adding safety. A few
codes a month costs well under $1/month.

## Public route

The family portal is public over Tailscale Funnel
(`https://nucwol3-ssd.taile72a68.ts.net:10000/`) so family do not need
Tailscale; the SMS allowlist is the gate, and the numbers themselves
stay server-side only (non-allowlisted numbers get the same generic
response and no code is ever sent). Andrew's late-night security split:
the **public link is a view-only webcam for allowlisted family/Voice
viewers only -- the admin profile is excluded from it entirely**
(entering that number publicly gets the generic response and no code,
and even a valid admin session cookie is not honored there), while
the **tailnet link (`:8500`) is the control room**: no SMS verification
at all, because tailnet membership is the protection, and the tailnet
visitor is the admin who can pan and change settings. The Service
Launcher card uses the tailnet link, not the public one. Hardening for the public route: generic
code-request responses (no allowlist oracle), per-number/per-IP/global
code rate limits using the Funnel-forwarded source IP, 5 code attempts,
hashed codes/sessions, HttpOnly Secure SameSite cookies, CSP with
framing limited to the Service Launcher, HSTS, no-referrer,
camera/microphone/geolocation permissions denied, minimal public
`/healthz`, and `/admin` refused on Funnel traffic entirely (its proxy
peer is loopback, so address checks alone would not keep it private).

## Status

v0.3.1 (Dec 23, 2026): go2rtc installed on the NUC, localhost-only
(127.0.0.1:1984) and video-only - the RTSP sources pull only the
video track (#video) and the portal consumes MJPEG, which has no
audio track, so conversations cannot ride the feed. Tapo Care/cloud
skipped, no microSD, Local Recording and Record Sound off. The
camera password lives only in go2rtc/camera.env (mode 600,
gitignored); while it is still the placeholder the portal keeps its
honest stub, and filling it in activates the feed within ~10 seconds
with no restart. PTZ is wired in v0.3.6 (below).

v0.3.3 (Dec 23, 2026): route split refined -- public allowlist excludes
the admin profile entirely, tailnet route needs no SMS and is admin.

v0.3.2 (Dec 23, 2026): public Funnel route with the hardening above;
Service Launcher card added.

v0.3.0 (Dec 23, 2026): SMS portal re-enabled with view-only family
roles, a single admin, live viewer counter/people panel, and persistent
visit totals. Feed was stubbed at that point (see v0.3.1);
admin control honestly returns 503 until `PORCH_CONTROL_URL` is set,
and settings already persist server-side.

## Run

Copy `.env.example` to `porch.env` on the server with real values
(never commit them), then `python3 server.py`. In SMS mode,
`SMS_MODE=dry-run` logs codes instead of texting.
Tests: `python3 -m unittest discover -s tests`.

## Pure video stream (v0.3.5)

The feed is a real H.264 video stream with no audio track, not just
JPEG frames. Transports, in order: WebRTC on the tailnet route
(signaling proxied by this app after auth; media is UDP to the NUC
tailnet address only), HLS on the public route (native in Safari/iOS;
playlists and segments proxied by this app after SMS auth, so go2rtc
stays localhost-only), and MJPEG `/stream` as the last-resort
fallback. Public remains view-only; WebRTC signaling is refused on
the public route entirely.


## ONVIF PTZ (v0.3.6)

Admin pan/tilt/home works on the tailnet route only. The portal
forwards accepted admin actions to a localhost-only ONVIF bridge
(ptz/onvif_ptz.py, 127.0.0.1:8137, OpenRC porch-ptz) that reads the
camera account from go2rtc/camera.env at request time, so password
rotation needs no restart and credentials are never logged. Tapo
quirks handled: service path /onvif/service, no Zoom element in pan
moves (it faults), PT1S timeout, and HomeSupported=false so home is
an absolute move to center. The camera has no ONVIF zoom; since v0.4.5 the zoom
buttons drive digital zoom on the video instead (see above).

## Event recordings + sensitivity (v0.4.0, Dec 24, 2026)

False motion alerts traced to the camera itself: the portal never
sent alerts, and its motion_alerts setting was only persisted, not
wired to the camera. Fixes, in layers:

- ONVIF CellMotion sensitivity lowered medium -> low on the camera
  (ModifyAnalyticsModules, verified by readback; profile backup kept
  on the NUC). MinCount/AlarmOnDelay ModifyRules was accepted but
  did not stick on readback, so it is not claimed.
- New porch-recorder OpenRC service (recorder/recorder.py): ONVIF
  PullPoint events, person-first. PeopleDetector triggers a clip
  immediately; generic motion only triggers after 10s sustained, so
  brief flicker/shadow/passing-car motion records nothing. A 5s
  segment ring buffer on the NUC gives 20s pre-buffer; recording
  continues while person/motion is present plus 30s post-buffer,
  minimum 45s, capped at 10 minutes per clip (a new clip starts if
  activity continues past the cap).
- Clips: HD 1080p video-only (audio track stripped at go2rtc and
  -an in ffmpeg, verified video-only on save; no Tapo cloud, no
  microSD, Record Sound stays off) to ONETB
  "Porch Camera Recordings/YYYY-MM-DD/YYYYMMDD-HHMMSS-person|motion.mp4".
  If ONETB is unmounted clips wait in recorder/clips-pending and
  move over when it returns.
- Retention: auto-delete after 30 days, plus oldest-first whenever
  the folder exceeds 50 GB. Only that folder is ever pruned.
  Math: HD stream ~1.14 Mbps, so a typical 90s clip is ~13 MB;
  even 20 clips/day is ~260 MB/day, ~8 GB per 30 days -- the cap
  is a backstop, not the norm. Continuous recording would have
  been ~12 GB/day for comparison.
- Tapo app push alerts are still the camera/app side: in the app,
  Detection -> Person Detection on, Motion Detection off (or Low),
  Baby Crying off, and a Detection Zone over the porch/driveway
  excluding street/trees. The NUC recorder cannot change app push
  settings; the ONVIF sensitivity drop should already quiet them.

## Desktop overhaul + viewing-log popup (v0.4.1, Dec 24, 2026)

Dad tested the public link on a laptop and the feed was a
phone-width card floating in a sea of empty page, with the
viewing log expanding inline over everything. Fixes:

- Signed-in page is now dynamic: the card width is derived from
  the height a 16:9 frame can actually use
  (calc((100dvh - 8rem)*16/9)), so desktops/laptops fill the
  real estate -- a little pixelly is fine, the stream is 720p.
  Mobile keeps a smaller full-width frame with clearance for
  the launcher hub controls. Login stays a narrow card.
  Tailnet admin gets a controls sidebar beside the feed on
  wide screens instead of pushing it up the page.
- Viewing now / total visits / recent visits live in a popup
  above the feed (people button opens it; X, tapping/clicking
  anywhere outside it, or Escape closes it). The log is no
  longer inline anywhere.
- Sign out moved to the top bar, left of the viewer count
  (public link only; tailnet control room still has none).
- The technical "Live video (HLS/WebRTC/compatibility mode)"
  label is gone on desktop and mobile; only a plain
  "Connecting live video..." shows until frames arrive.
- Bug caught by screenshot: the hidden MJPEG fallback was
  stacking a black box under the video because
  .feed{display:block} overrode the hidden attribute.

## Soft auto-reconnect on return (v0.4.2, Dec 24, 2026)

Andrew came back to the page and the feed was frozen on a
9-minute-old frame: backgrounding the phone kills the media
session, and the player had no recovery path short of a manual
refresh. Now the player heals itself, no reload ever:

- On returning to the page (visibility, bfcache pageshow,
  focus, back-online) it nudges playback and checks whether
  frames are actually advancing; a healthy feed is left alone,
  a frozen one re-signals the transport that was working
  (WebRTC/HLS/MJPEG) under a plain "Reconnecting live video..."
  label, keeping the last frame on screen meanwhile.
- A disconnected/failed WebRTC session reconnects on its own
  (3s grace for a transient disconnect).
- A watchdog while watching re-signals after 7s with no frame
  progress, or a connect attempt that never lands in 20s, with
  backoff on repeated failures so it never storms.
- HLS and MJPEG reconnects cache-bust their URLs so a dead
  backgrounded stream is really re-fetched.
- The viewer heartbeat also fires immediately on return, so
  the viewer count is fresh without waiting for the interval.

## Landscape frame fit (v0.4.3, Dec 24, 2026)

Andrew turned his phone sideways and the feed filled the width
but ran off the top and bottom -- great seeing it big, bad
missing action you have to scroll to see. Same risk on a short
desktop window. Now the signed-in page is exactly one viewport
tall with no scrolling: the card/stage flex to the height left
after the top bar and the feed letterboxes (object-fit:contain)
inside it, so the whole 16:9 frame is always visible at the
largest size that fits. Landscape phones get a compact top bar
(clear of the launcher Awake/X pills), thin padding, and the
admin controls move to a slim sidebar instead of sitting under
the feed. Portrait keeps its hub clearance; login stays narrow.
