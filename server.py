#!/usr/bin/env python3
"""Porch Camera page + (stub) live feed.

Config via environment (see .env.example). Real values live in a
server-side env file, never in the repo.

Route-based access (Andrew's design):
- Public Funnel route: SMS-code login for allowlisted *viewers* only.
  The admin profile is excluded entirely -- entering that number gets
  the same generic response and no code. View-only for everyone.
- Tailnet Serve route: no SMS verification at all. Tailnet membership
  is the protection, and the tailnet visitor is the admin (pan/settings).
The route is distinguished server-side by the Tailscale-Funnel-Request
marker Funnel adds; the app binds loopback so Serve/Funnel is the only
way in. AUTH_MODE=tailnet additionally disables the public SMS path.

Stream: pure H.264 video, no audio track, three transports in order:
WebRTC on the tailnet route (lowest latency; UDP to the NUC's tailnet
address, signaling proxied here after auth), HLS on the public route
(native in Safari/iOS, ~1-2s behind live; playlists/segments proxied
here after auth so go2rtc itself stays localhost-only), and the MJPEG
/stream as last-resort fallback. All three are stubs until the camera
password is filled in. GO2RTC_URL may be set ahead of time; it only
takes effect once go2rtc/camera.env holds a real password, so the stub
stays honest until then. Camera control
similarly forwards to PORCH_CONTROL_URL when set; until then an admin
control attempt honestly returns 503 instead of pretending it moved.
"""
import base64
import html
import json
import os
import re
import secrets
import urllib.parse
import urllib.request
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from auth import Auth, normalize_phone, normalize_profile

BASE = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("PORCH_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORCH_PORT", "8134"))
AUTH_MODE = os.environ.get("AUTH_MODE", "tailnet").strip().lower()
if AUTH_MODE not in ("tailnet", "sms"):
    AUTH_MODE = "sms"  # fail closed on a typo
SMS_MODE = os.environ.get("SMS_MODE", "dry-run")
GO2RTC_URL = os.environ.get("GO2RTC_URL", "")
GO2RTC_API = os.environ.get("GO2RTC_API", "http://127.0.0.1:1984").rstrip("/")
CONTROL_URL = os.environ.get("PORCH_CONTROL_URL", "")
CAMERA_ENV = os.environ.get(
    "PORCH_CAMERA_ENV", os.path.join(BASE, "go2rtc", "camera.env"))
_CAMERA_PLACEHOLDERS = {"", "REPLACE_ME", "CHANGE_ME", "placeholder"}


def camera_credential_ready():
    """True once camera.env holds a real password (not the placeholder)."""
    try:
        with open(CAMERA_ENV) as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("CAMERA_PASSWORD="):
                    value = line.split("=", 1)[1].strip().strip("'\"")
                    return value not in _CAMERA_PLACEHOLDERS
    except OSError:
        pass
    return False


def effective_go2rtc_url():
    """GO2RTC_URL, but only once the camera credential is present."""
    return GO2RTC_URL if (GO2RTC_URL and camera_credential_ready()) else ""
COOKIE = "porch_session"
CONTROL_ACTIONS = ("pan_left", "pan_right", "pan_up", "pan_down",
                   "pan_home", "zoom_in", "zoom_out")
SETTING_CHOICES = {
    "night_mode": ("auto", "on", "off"),
    "motion_alerts": ("on", "off"),
}
DEFAULT_SETTINGS = {"night_mode": "auto", "motion_alerts": "on"}


def load_allowlist():
    """PORCH_ALLOWLIST JSON: phone -> "Name" (viewer) or
    {"name": "Name", "role": "viewer"|"admin"}. Server-side only."""
    raw = os.environ.get("PORCH_ALLOWLIST", "{}")
    out = {}
    for phone, value in json.loads(raw).items():
        norm = normalize_phone(phone)
        if norm:
            out[norm] = normalize_profile(value)
    return out


AUTH = Auth(
    os.environ.get("PORCH_DB", os.path.join(BASE, "porch.db")),
    os.environ.get("PORCH_SECRET", "dev-only-change-me"),
    load_allowlist(),
)


def _tailnet_token():
    """Server-held token for the implicit tailnet-admin session.

    Stored mode-600 beside the DB, never sent to a browser. Presence and
    visit counting key off it exactly like a normal session."""
    path = os.environ.get("PORCH_TAILNET_TOKEN_FILE",
                          os.path.join(BASE, ".tailnet-session"))
    try:
        token = open(path).read().strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(token)
    except OSError:
        pass
    return token


TAILNET_TOKEN = _tailnet_token()
_admin_phone, _admin_profile = AUTH.admin_profile()
if _admin_phone:
    AUTH.ensure_session(TAILNET_TOKEN, _admin_phone)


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
display:flex;min-height:100vh;align-items:flex-start;justify-content:center;padding:5.25rem 1rem 1rem;box-sizing:border-box}}
.card{{background:#131d31;padding:1.5rem;border-radius:16px;max-width:34rem;width:100%;box-sizing:border-box}}
h1{{font-size:1.4rem;margin:0}} p{{color:#9fb2cc;line-height:1.5}}
input,select{{width:100%;box-sizing:border-box;padding:.8rem;font-size:1.1rem;border-radius:10px;
border:1px solid #2b3c5c;background:#0b1220;color:#fff;margin:.5rem 0}}
button{{padding:.8rem 1rem;font-size:1rem;border:0;border-radius:10px;
background:#2563eb;color:#fff;cursor:pointer}}
button.wide{{width:100%}} button.secondary{{background:#24365a}}
.msg{{color:#fbbf24}} .stub{{background:#0b1220;border:1px dashed #2b3c5c;border-radius:12px;
padding:3rem 1rem;text-align:center;color:#9fb2cc}}
.feed{{width:100%;border-radius:12px;background:#000;display:block}}
.feed[hidden]{{display:none}}
a{{color:#93c5fd}} .topbar{{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap;filter:none}} .topbar h1{{flex:1 1 auto;min-width:0}}
.people{{position:relative;flex:0 0 auto;background:#24365a;border-radius:999px;padding:.55rem .8rem;font-size:1.05rem}}
.badge{{background:#2563eb;border-radius:999px;padding:.05rem .45rem;font-weight:700}}
.role{{display:inline-block;border:1px solid #2b3c5c;border-radius:999px;padding:.15rem .6rem;color:#bfdbfe}}
label{{color:#cbd5e1}} .muted{{color:#9fb2cc;font-size:.92rem}}
/* Viewer (signed-in) page: the feed is the page, and the WHOLE
   frame is always visible -- no scrolling to catch action at the
   top or bottom. The page is exactly one viewport tall; the card
   and stage flex to the height actually left after the top bar,
   and the feed letterboxes (object-fit:contain) inside that box,
   so landscape phones and short desktop windows shrink the frame
   to fit instead of pushing it off-screen. Login/admin pages
   keep the narrow card above. */
body:has(.viewer-shell){{height:100dvh;min-height:0;overflow:hidden;
padding:.75rem;align-items:stretch}}
.card:has(.viewer-shell){{max-width:none;height:100%;max-height:100%;
padding:.85rem 1rem 1rem;display:flex;flex-direction:column;
width:min(100%,calc((100dvh - 6.75rem)*16/9 + 2rem))}}
.card:has(.admin-shell){{width:min(100%,calc((100dvh - 6.75rem)*16/9 + 22rem))}}
.viewer-shell{{display:flex;flex-direction:column;flex:1 1 auto;min-height:0}}
.viewer-shell .topbar{{margin-bottom:.55rem;flex:0 0 auto}}
.title-wrap{{display:flex;align-items:center;gap:.7rem;flex-wrap:wrap;min-width:0}}
.title-wrap p{{margin:0}}
.stage{{display:grid;grid-template-columns:minmax(0,1fr);
grid-template-rows:minmax(0,1fr);gap:1rem;align-items:stretch;
flex:1 1 auto;min-height:0}}
.feed-wrap{{min-width:0;min-height:0;height:100%;display:flex;flex-direction:column}}
.feed-viewport{{flex:1 1 auto;min-height:0;min-width:0;overflow:hidden;
border-radius:12px;position:relative;background:#000;touch-action:none}}
.viewer-shell .feed{{width:100%;height:100%;
object-fit:contain;object-position:center;transform-origin:center;
transition:transform .25s ease}}
.feed-viewport.zoomed .feed{{cursor:grab}}
.feed-viewport.dragging .feed{{cursor:grabbing;transition:none}}
.viewer-shell .stub{{flex:1 1 auto;display:flex;align-items:center;justify-content:center}}
.feed-foot{{display:flex;align-items:center;justify-content:space-between;gap:1rem;margin-top:.45rem;flex:0 0 auto}}
.feed-foot p{{margin:0}}
.feed-foot:has(p:empty){{display:none}}
.top-actions{{display:flex;align-items:center;gap:.9rem;flex:0 0 auto}}
.top-actions p{{margin:0}}
.controls{{display:grid;grid-template-columns:repeat(3,1fr);gap:.5rem;margin:0 0 1rem}}
.controls button{{background:#24365a;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}} .status{{min-height:1.5rem;color:#fbbf24}}
.admin-shell .stage>section{{min-height:0;overflow-y:auto}}
@media(min-width:1000px){{
.admin-shell .stage{{grid-template-columns:minmax(0,1fr) 19rem;
grid-template-rows:minmax(0,1fr)}}
.admin-shell .controls{{margin-top:.2rem}}}}
@media(max-width:999px){{
.admin-shell .stage{{grid-template-rows:minmax(0,1fr) auto}}}}
@media(max-width:700px) and (orientation:portrait){{
/* Hub Awake/X pills float over the top-right (safe-area + 52px);
   4.75rem left the viewer-count button underneath them (Dec 24
   screenshot). Reserve the full pill row so title + count sit
   clear below it in portrait; landscape reserves right instead. */
body:has(.viewer-shell){{padding:max(7rem,calc(env(safe-area-inset-top) + 4.75rem)) .6rem .6rem}}
.card:has(.viewer-shell){{width:100%;padding:.8rem .8rem 1rem}}
.viewer-shell h1{{font-size:1.2rem}}
.viewer-shell .topbar{{flex-wrap:nowrap}}
.viewer-shell .role{{font-size:.82rem}}}}
/* Landscape phones: height is the scarce dimension. Compact top
   bar (clear of the launcher Awake/X pills at top right), thin
   padding, admin controls become a slim sidebar instead of a
   block under the feed -- the frame gets every remaining pixel
   and still fits whole, no scroll. */
@media(orientation:landscape) and (max-height:600px){{
body:has(.viewer-shell){{padding:.4rem}}
.card:has(.viewer-shell){{width:100%;padding:.45rem .6rem .55rem}}
.viewer-shell .topbar{{margin-bottom:.35rem;padding-right:12rem;flex-wrap:nowrap}}
.viewer-shell h1{{font-size:1.05rem}}
.viewer-shell .people{{padding:.35rem .6rem;font-size:.95rem}}
.viewer-shell .role{{font-size:.78rem}}
.admin-shell .stage{{grid-template-columns:minmax(0,1fr) 13rem;
grid-template-rows:minmax(0,1fr);gap:.6rem}}
.admin-shell .controls{{gap:.35rem;margin:0 0 .5rem}}
.admin-shell .controls button{{padding:.45rem .3rem;font-size:.85rem}}
.admin-shell select{{padding:.45rem}}
.admin-shell .status{{min-height:1.1rem}}}}
/* Viewing log lives in a popup above the feed, never inline:
   X, tapping/clicking anywhere outside it, or Escape closes it. */
.people-backdrop{{position:fixed;inset:0;z-index:50;background:rgba(3,7,17,.72);
display:flex;align-items:center;justify-content:center;padding:1rem;box-sizing:border-box}}
.people-backdrop[hidden]{{display:none}}
.people-pop{{background:#131d31;border:1px solid #2b3c5c;border-radius:16px;
width:min(92vw,34rem);max-height:85dvh;overflow:auto;padding:1.1rem 1.25rem;
box-shadow:0 1.5rem 4rem rgba(0,0,0,.55);box-sizing:border-box}}
.people-head{{display:flex;align-items:center;justify-content:space-between;gap:1rem}}
.people-pop h2{{font-size:1.05rem;margin:.4rem 0 .6rem}}
.people-head h2{{margin:0;font-size:1.2rem}}
.people-pop ul{{margin:.4rem 0;padding-left:1.2rem;color:#cbd5e1;line-height:1.55}}
.people-close{{flex:0 0 auto;width:2.6rem;height:2.6rem;padding:0;border-radius:999px;
background:#24365a;font-size:1.15rem;line-height:1}}
</style></head><body><div class="card">{body}</div></body></html>"""

VIEWER_JS = """
<script>
const countEl=document.getElementById('viewerCount');
const panel=document.getElementById('peoplePanel');
const listEl=document.getElementById('viewerList');
const totalEl=document.getElementById('totalVisits');
const recentEl=document.getElementById('recentVisits');
function fmt(ts){return new Date(ts*1000).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});}
function since(ts){const s=Math.max(0,Math.floor(Date.now()/1000-ts));if(s<60)return s+'s';const m=Math.floor(s/60);if(m<60)return m+'m';return Math.floor(m/60)+'h '+(m%60)+'m';}
function render(data){
  countEl.textContent=data.active_count;
  totalEl.textContent=data.total_visits;
  listEl.replaceChildren();
  if(!data.viewers.length){const li=document.createElement('li');li.textContent='Nobody else is viewing right now.';listEl.append(li);}
  for(const v of data.viewers){const li=document.createElement('li');
    li.textContent=v.name+' ('+v.role+') — viewing since '+fmt(v.viewing_since)+' ('+since(v.viewing_since)+')'+(v.sessions>1?' · '+v.sessions+' screens':'');
    listEl.append(li);}
  recentEl.replaceChildren();
  for(const v of data.recent_visits){const li=document.createElement('li');
    li.textContent=v.name+' — '+fmt(v.started_at)+(v.active?' · still viewing':' · last seen '+fmt(v.last_seen_at));
    recentEl.append(li);}
}
async function heartbeat(){
  try{const r=await fetch('/api/presence',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
  if(r.ok)render(await r.json());}catch(e){}
}
const peopleBtn=document.getElementById('peopleBtn');
const closeBtn=document.getElementById('peopleClose');
function setPanel(open){
  panel.hidden=!open;
  peopleBtn.setAttribute('aria-expanded',open?'true':'false');
  if(open){heartbeat();closeBtn.focus();}
  else peopleBtn.focus();
}
peopleBtn.addEventListener('click',()=>setPanel(panel.hidden));
closeBtn.addEventListener('click',()=>setPanel(false));
panel.addEventListener('click',ev=>{if(ev.target===panel)setPanel(false);});
document.addEventListener('keydown',ev=>{
  if(ev.key==='Escape'&&!panel.hidden)setPanel(false);});
document.addEventListener('visibilitychange',()=>{
  if(!document.hidden)heartbeat();});
window.addEventListener('pageshow',e=>{if(e.persisted)heartbeat();});
heartbeat(); setInterval(heartbeat,10000);
window.addEventListener('pagehide',()=>{navigator.sendBeacon('/api/leave','{}');});
</script>
"""

ADMIN_JS = """
<script>
const statusEl=document.getElementById('controlStatus');
async function postJson(url,data){
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  let body={}; try{body=await r.json();}catch(e){}
  statusEl.textContent=body.message||body.error||('Request finished ('+r.status+').');
}
const directional=new Set(['pan_left','pan_right','pan_up','pan_down']);
// Digital zoom: this Tapo has no optical/ONVIF zoom, so +/- Zoom
// scale the video itself (1x-4x) instead of asking the camera.
// Drag the zoomed video to look around; Home resets to 1x.
const feedViewport=document.querySelector('.feed-viewport');
const feedEls=[document.getElementById('feedVideo'),
  document.getElementById('feedMjpeg')].filter(Boolean);
let zoomLevel=1,zoomX=0,zoomY=0;
function clampZoomPan(){
  if(!feedViewport)return;
  const r=feedViewport.getBoundingClientRect();
  const mx=Math.max(0,(zoomLevel-1)*r.width/2);
  const my=Math.max(0,(zoomLevel-1)*r.height/2);
  zoomX=Math.min(mx,Math.max(-mx,zoomX));
  zoomY=Math.min(my,Math.max(-my,zoomY));
}
function applyZoom(announce){
  clampZoomPan();
  const t='translate('+zoomX+'px,'+zoomY+'px) scale('+zoomLevel+')';
  feedEls.forEach(el=>{el.style.transform=t;});
  if(feedViewport)feedViewport.classList.toggle('zoomed',zoomLevel>1);
  if(announce){
    statusEl.textContent=zoomLevel>1
      ?('Digital zoom '+zoomLevel.toFixed(2).replace(/0+$/,'').replace(/\\.$/,'')+
        '\u00d7 \u2014 drag the video to look around.')
      :'Digital zoom off (1\u00d7) \u2014 whole frame visible.';
  }
}
function setZoom(next){
  zoomLevel=Math.min(4,Math.max(1,next));
  if(zoomLevel===1){zoomX=0;zoomY=0;}
  applyZoom(true);
}
if(feedViewport){
  let drag=null;
  feedViewport.addEventListener('pointerdown',ev=>{
    if(zoomLevel<=1)return;
    drag={id:ev.pointerId,x:ev.clientX,y:ev.clientY,zx:zoomX,zy:zoomY};
    try{feedViewport.setPointerCapture(ev.pointerId);}catch(e){}
    feedViewport.classList.add('dragging');
  });
  feedViewport.addEventListener('pointermove',ev=>{
    if(!drag||ev.pointerId!==drag.id)return;
    zoomX=drag.zx+(ev.clientX-drag.x);
    zoomY=drag.zy+(ev.clientY-drag.y);
    applyZoom(false);
  });
  const endDrag=ev=>{
    if(drag&&ev.pointerId===drag.id){
      drag=null;feedViewport.classList.remove('dragging');}
  };
  feedViewport.addEventListener('pointerup',endDrag);
  feedViewport.addEventListener('pointercancel',endDrag);
  feedViewport.addEventListener('dblclick',()=>{
    setZoom(zoomLevel>1?1:2);});
  window.addEventListener('resize',()=>applyZoom(false));
}
document.querySelectorAll('[data-action]').forEach(btn=>{
  const action=btn.dataset.action;
  if(action==='zoom_in'||action==='zoom_out'){
    btn.addEventListener('click',()=>{
      setZoom(zoomLevel*(action==='zoom_in'?1.5:1/1.5));});
    return;
  }
  if(!directional.has(action)){
    btn.addEventListener('click',()=>{
      if(action==='pan_home'&&zoomLevel!==1){zoomLevel=1;zoomX=0;zoomY=0;applyZoom(false);}
      statusEl.textContent='Sending '+btn.textContent.trim()+'…';
      postJson('/api/control',{action,mode:'nudge'});});
    return;
  }
  let holdTimer=null,repeatTimer=null,holding=false,activePointer=null;
  const stopHold=()=>{
    if(holdTimer){clearTimeout(holdTimer);holdTimer=null;}
    if(repeatTimer){clearInterval(repeatTimer);repeatTimer=null;}
    if(holding){holding=false;postJson('/api/control',{action,mode:'stop'});}
    activePointer=null;
  };
  btn.addEventListener('pointerdown',ev=>{
    ev.preventDefault();activePointer=ev.pointerId;
    try{btn.setPointerCapture(ev.pointerId);}catch(e){}
    holdTimer=setTimeout(()=>{
      holding=true;statusEl.textContent='Moving '+btn.textContent.trim()+'… release to stop.';
      postJson('/api/control',{action,mode:'start'});
      repeatTimer=setInterval(()=>postJson('/api/control',{action,mode:'start'}),650);
    },300);
  });
  btn.addEventListener('pointerup',ev=>{
    if(activePointer!==null&&ev.pointerId!==activePointer)return;
    ev.preventDefault();
    if(holding){stopHold();statusEl.textContent='Stopped.';}
    else{
      if(holdTimer){clearTimeout(holdTimer);holdTimer=null;}
      activePointer=null;statusEl.textContent='Nudging '+btn.textContent.trim()+'…';
      postJson('/api/control',{action,mode:'nudge'});
    }
  });
  btn.addEventListener('pointercancel',stopHold);
  btn.addEventListener('lostpointercapture',()=>{if(holding)stopHold();});
  btn.addEventListener('contextmenu',ev=>ev.preventDefault());
});
window.addEventListener('pagehide',()=>{
  navigator.sendBeacon('/api/control',new Blob([JSON.stringify({action:'pan_left',mode:'stop'})],{type:'application/json'}));
});
document.getElementById('settingsForm').addEventListener('submit',ev=>{
  ev.preventDefault(); statusEl.textContent='Saving settings…';
  postJson('/api/settings',{night_mode:document.getElementById('nightMode').value,
    motion_alerts:document.getElementById('motionAlerts').value});});
</script>
"""

VIDEO_JS = """
<script>
(function(){
const v=document.getElementById('feedVideo');
const img=document.getElementById('feedMjpeg');
const mode=document.getElementById('feedMode');
if(!v)return;
const preferred=v.dataset.webrtc==='1'?'webrtc':'hls';
let generation=0,pc=null,transport='',settled=false,everPlayed=false;
let attemptStarted=Date.now(),lastProgressAt=Date.now(),lastTime=-1,lastFrames=-1;
let hiddenAt=0,failures=0,lastReconnectAt=0;
let checkTimer=null,retryTimer=null,disconnectTimer=null;
function label(t){mode.textContent=t;}
function connectingLabel(){
  label(everPlayed?'Reconnecting live video…':'Connecting live video…');}
function frames(){
  try{const q=v.getVideoPlaybackQuality&&v.getVideoPlaybackQuality();
    return q?q.totalVideoFrames:-1;}catch(e){return -1;}}
function noteProgress(){
  const t=v.currentTime,f=frames();
  if(t>lastTime+0.05||t<lastTime-1||(f>=0&&f>lastFrames)){
    lastTime=t;lastFrames=f;lastProgressAt=Date.now();return true;}
  return false;}
function closePc(){if(pc){try{pc.close();}catch(e){}pc=null;}}
function clearTimers(){
  [checkTimer,retryTimer,disconnectTimer].forEach(t=>{if(t)clearTimeout(t);});
  checkTimer=retryTimer=disconnectTimer=null;}
function mjpeg(gen){
  if(gen!==generation)return;
  transport='mjpeg';settled=false;attemptStarted=Date.now();
  closePc();try{v.pause();}catch(e){}
  v.hidden=true;img.hidden=false;
  // Cache-bust so a stream killed while backgrounded is re-fetched,
  // not served the frozen last frame.
  img.src='/stream?r='+Date.now();
  connectingLabel();
}
img.addEventListener('load',()=>{
  if(transport==='mjpeg'){settled=true;everPlayed=true;failures=0;label('');}});
img.addEventListener('error',()=>{
  if(transport!=='mjpeg'||img.hidden)return;
  // Replacing the src aborts the old stream and can fire error at
  // once; only treat it as failure if nothing loaded shortly after.
  setTimeout(()=>{
    if(transport==='mjpeg'&&!settled&&img.complete&&!img.naturalWidth)
      scheduleRetry();},1500);});
function hls(gen){
  if(gen!==generation)return;
  if(!v.canPlayType('application/vnd.apple.mpegurl'))return mjpeg(gen);
  transport='hls';settled=false;attemptStarted=Date.now();
  closePc();v.srcObject=null;v.hidden=false;img.hidden=true;
  connectingLabel();
  v.src='/video.m3u8?r='+Date.now();
  setTimeout(()=>{if(gen===generation&&transport==='hls'&&!settled
    &&v.readyState<2)mjpeg(gen);},8000);
  v.play().catch(()=>{});
}
async function webrtc(gen){
  if(gen!==generation)return;
  if(!window.RTCPeerConnection)return hls(gen);
  transport='webrtc';settled=false;attemptStarted=Date.now();
  closePc();connectingLabel();
  const mine=new RTCPeerConnection({iceServers:[]});pc=mine;
  mine.addTransceiver('video',{direction:'recvonly'});
  mine.ontrack=e=>{if(gen!==generation)return;
    v.removeAttribute('src');v.srcObject=e.streams[0];
    v.hidden=false;img.hidden=true;v.play().catch(()=>{});};
  mine.addEventListener('connectionstatechange',()=>{
    if(gen!==generation||pc!==mine)return;
    const s=mine.connectionState;
    if(s==='failed'||s==='closed')reconnect();
    else if(s==='disconnected'){
      if(disconnectTimer)clearTimeout(disconnectTimer);
      disconnectTimer=setTimeout(()=>{
        if(pc===mine&&mine.connectionState==='disconnected')reconnect();
      },3000);}
    else if(s==='connected'&&disconnectTimer){
      clearTimeout(disconnectTimer);disconnectTimer=null;}});
  mine.addEventListener('iceconnectionstatechange',()=>{
    if(gen===generation&&pc===mine
      &&mine.iceConnectionState==='failed')reconnect();});
  const timer=setTimeout(()=>{
    if(gen===generation&&transport==='webrtc'&&!settled){
      if(pc===mine)pc=null;try{mine.close();}catch(e){}hls(gen);}},6000);
  try{
    const offer=await mine.createOffer();
    await mine.setLocalDescription(offer);
    await new Promise(res=>{if(mine.iceGatheringState==='complete')res();
      else mine.addEventListener('icegatheringstatechange',
        ()=>{if(mine.iceGatheringState==='complete')res();});
      setTimeout(res,2500);});
    if(gen!==generation){try{mine.close();}catch(e){}return;}
    const r=await fetch('/api/webrtc',{method:'POST',
      headers:{'Content-Type':'application/sdp'},
      body:mine.localDescription.sdp});
    if(!r.ok)throw new Error('signaling '+r.status);
    const answer=await r.text();
    if(gen!==generation){try{mine.close();}catch(e){}return;}
    await mine.setRemoteDescription({type:'answer',sdp:answer});
  }catch(e){
    clearTimeout(timer);
    if(gen!==generation)return;
    if(pc===mine)pc=null;try{mine.close();}catch(_){}hls(gen);}
}
function start(kind){
  clearTimers();generation++;const gen=generation;
  settled=false;attemptStarted=Date.now();lastProgressAt=Date.now();
  lastTime=-1;lastFrames=-1;
  if(kind==='mjpeg')mjpeg(gen);
  else if(kind==='hls')hls(gen);
  else webrtc(gen);
}
// Soft reconnect: re-signal the transport that was working, keeping
// the last frame on screen under a plain label. Never a page reload.
function reconnect(){
  if(document.hidden)return; // the visibility return handles it
  const now=Date.now();
  if(now-lastReconnectAt<2000)return;
  lastReconnectAt=now;failures++;
  start(transport||preferred);
}
function scheduleRetry(){
  if(document.hidden||retryTimer)return;
  const delay=Math.min(15000,2000*Math.pow(2,Math.min(failures,3)));
  retryTimer=setTimeout(()=>{
    retryTimer=null;lastReconnectAt=0;reconnect();},delay);
}
v.addEventListener('playing',()=>{
  settled=true;everPlayed=true;failures=0;label('');
  lastTime=-1;lastFrames=-1;noteProgress();});
v.addEventListener('timeupdate',noteProgress);
v.addEventListener('error',()=>{
  if(transport==='hls'&&!settled)mjpeg(generation);
  else if(settled)scheduleRetry();});
// Returning to the page (app switch, lock screen, bfcache restore):
// backgrounding kills the media session but leaves the last frame
// frozen on screen. Nudge playback, and only re-signal if frames
// truly are not advancing -- a healthy feed is left alone.
function returned(force){
  if(document.hidden)return;
  const away=hiddenAt?Date.now()-hiddenAt:0;hiddenAt=0;
  lastProgressAt=Date.now(); // watchdog grace while we check
  if(force&&everPlayed){lastReconnectAt=0;reconnect();return;}
  if(transport==='mjpeg'){
    if(away>3000||!img.src||(img.complete&&!img.naturalWidth)){
      lastReconnectAt=0;reconnect();}
    return;}
  if(pc&&['failed','closed','disconnected'].indexOf(pc.connectionState)>=0){
    lastReconnectAt=0;reconnect();return;}
  const t0=v.currentTime,f0=frames();
  if(v.paused)v.play().catch(()=>{});
  if(checkTimer)clearTimeout(checkTimer);
  checkTimer=setTimeout(()=>{
    checkTimer=null;
    if(document.hidden)return;
    const advanced=v.currentTime>t0+0.1||(f0>=0&&frames()>f0);
    if(!advanced&&(everPlayed||away>3000)){
      lastReconnectAt=0;reconnect();}
  },1200);
}
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){
    hiddenAt=Date.now();
    if(checkTimer){clearTimeout(checkTimer);checkTimer=null;}
  }else returned(false);});
window.addEventListener('pagehide',()=>{hiddenAt=Date.now();});
window.addEventListener('pageshow',e=>{if(e.persisted)returned(false);});
window.addEventListener('focus',()=>returned(false));
window.addEventListener('online',()=>returned(true));
// Freeze watchdog while watching: no frame progress for 7s, or a
// connect attempt that never lands in 20s, re-signals by itself.
setInterval(()=>{
  if(document.hidden)return;
  noteProgress();
  const now=Date.now();
  if(settled&&transport!=='mjpeg'&&now-lastProgressAt>7000)reconnect();
  else if(!settled&&now-attemptStarted>20000){
    lastReconnectAt=0;reconnect();}
},2000);
start(preferred);
})();
</script>
"""


def feed_html(public=False):
    if effective_go2rtc_url():
        # Pure H.264 video element first (WebRTC tailnet / HLS public),
        # MJPEG <img> only as the fallback the script reveals on failure.
        rtc = "0" if public else "1"
        return ("<div class='feed-wrap'><div class='feed-viewport'>"
                "<video class='feed' id='feedVideo' data-webrtc='" + rtc + "' "
                "autoplay muted playsinline aria-label='Porch camera video'></video>"
                "<img class='feed' id='feedMjpeg' hidden alt=''></div>"
                "<div class='feed-foot'><p class='muted' id='feedMode' "
                "role='status'>Connecting live video…</p></div></div>"
                + VIDEO_JS)
    return ("<div class='feed-wrap'><div class='stub'>Live feed coming "
            "soon — camera not installed yet.</div>"
            "</div>")


def viewer_body(user, public=False):
    name = html.escape(user["name"])
    role = user["role"]
    # The public Funnel link is view-only for everyone, admin included;
    # pan/settings exist only on the tailnet route. The server enforces
    # this in _require_admin; hiding controls here is just honesty.
    if public:
        role_label = "View only on this public link"
    elif role == "admin":
        role_label = ""
    else:
        role_label = "View only"
    admin = ""
    if role == "admin" and not public:
        settings = dict(DEFAULT_SETTINGS)
        settings.update(AUTH.get_settings())
        def options(key):
            return "".join(
                f"<option value='{v}'{' selected' if settings.get(key) == v else ''}>{v}</option>"
                for v in SETTING_CHOICES[key])
        admin = f"""
        <section aria-label="Camera controls">
        <div class="controls">
          <span></span><button type="button" data-action="pan_up">▲ Up</button><span></span>
          <button type="button" data-action="pan_left">◀ Left</button>
          <button type="button" data-action="pan_home">⌂ Home</button>
          <button type="button" data-action="pan_right">Right ▶</button>
          <button type="button" data-action="zoom_out">− Zoom</button>
          <button type="button" data-action="pan_down">▼ Down</button>
          <button type="button" data-action="zoom_in">+ Zoom</button>
        </div>
        <form id="settingsForm">
          <label>Night mode <select id="nightMode">{options('night_mode')}</select></label>
          <label>Motion alerts <select id="motionAlerts">{options('motion_alerts')}</select></label>
          <button class="wide" type="submit">Save settings</button>
        </form>
        <p class="status" id="controlStatus" role="status"></p>
        </section>
        {ADMIN_JS}"""
    role_html = f'<p><span class="role">{role_label}</span></p>' if role_label else ''
    sign_out = '<p><a href="/logout">Sign out</a></p>' if public else ''
    shell = "viewer-shell admin-shell" if admin else "viewer-shell"
    feed = feed_html(public=public)
    return f"""
    <main class="{shell}">
    <div class="topbar"><div class="title-wrap"><h1>Porch Camera</h1>{role_html}</div>
      <div class="top-actions">{sign_out}
      <button class="people" id="peopleBtn" type="button" aria-label="See who is viewing"
        aria-haspopup="dialog" aria-expanded="false" aria-controls="peoplePanel">
        👥 <span class="badge" id="viewerCount">–</span></button></div></div>
    <div class="stage">
    {feed}
    {admin}
    </div>
    </main>
    <div class="people-backdrop" id="peoplePanel" hidden>
      <section class="people-pop" role="dialog" aria-modal="true"
        aria-label="People viewing">
        <div class="people-head"><h2>Viewing now</h2>
          <button class="people-close" id="peopleClose" type="button"
            aria-label="Close viewing log">✕</button></div>
        <ul id="viewerList"></ul>
        <p><strong>Total visits:</strong> <span id="totalVisits">–</span></p>
        <h2>Recent visits</h2><ul id="recentVisits"></ul>
      </section>
    </div>
    {VIEWER_JS}"""



_HLS_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_HLS_N = re.compile(r"^[0-9]{1,10}$")


def rewrite_hls_playlist(text):
    """Point go2rtc's relative HLS URLs at this app's authed proxy routes."""
    text = text.replace("hls/playlist.m3u8?", "/hls/playlist.m3u8?")
    text = text.replace("segment.ts?", "/hls/segment.ts?")
    return text


SECURITY_HEADERS = {
    # The Service Launcher (tailnet :8462) is the only page allowed to
    # frame the portal; every other site gets frame-ancestors 'self'.
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
        "connect-src 'self'; "
        "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "form-action 'self'; base-uri 'none'; "
        "frame-ancestors 'self' https://nucwol3-ssd.taile72a68.ts.net:8462"),
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Strict-Transport-Security": "max-age=31536000",
}
MAX_BODY = 16384


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _security_headers(self):
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)

    def _is_funnel(self):
        # Tailscale Funnel marks public-internet requests; Serve (tailnet)
        # requests carry identity headers instead and no funnel marker.
        return bool(self.headers.get("Tailscale-Funnel-Request"))

    def _send(self, status, body, ctype="text/html; charset=utf-8", extra=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self._security_headers()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, obj):
        return self._send(status, json.dumps(obj), "application/json")

    def _ip(self):
        # The app binds loopback only; Tailscale Serve/Funnel is the sole
        # proxy in front and it *replaces* X-Forwarded-For with the real
        # source address, so a loopback peer may trust it. That makes the
        # per-IP code rate limit count real public visitors, not 127.0.0.1.
        peer = self.client_address[0]
        if peer.startswith("127.") or os.environ.get("PORCH_TRUST_XFF") == "1":
            xff = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            if xff and all(c in "0123456789abcdefABCDEF.:%_" for c in xff):
                return xff
        return peer

    def _cookie_token(self):
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        morsel = jar.get(COOKIE)
        return morsel.value if morsel else None

    def _token(self):
        return TAILNET_TOKEN if not self._is_funnel() else self._cookie_token()

    def _user(self):
        if not self._is_funnel():
            phone, profile = AUTH.admin_profile()
            return {"phone": phone or "", "name": profile["name"],
                    "role": "admin", "created": 0}
        if AUTH_MODE != "sms":
            return None
        user = AUTH.session_user(self._cookie_token())
        if user and user["role"] == "admin":
            return None  # admin profile excluded from the public route
        return user

    def _require_user(self):
        user = self._user()
        if not user:
            self._json(401, {"ok": False, "error": "login required"})
        return user

    def _require_admin(self):
        user = self._require_user()
        if not user:
            return None
        if self._is_funnel():
            # Public link is view-only for everyone, even the admin
            # profile. Pan/settings require the tailnet route.
            AUTH.audit("control_denied_public", user["phone"], self._ip(), self.path)
            self._json(403, {"ok": False,
                             "error": "view-only on the public link: "
                                      "pan/settings need the tailnet link"})
            return None
        if user["role"] != "admin":
            AUTH.audit("control_denied_viewer", user["phone"], self._ip(), self.path)
            self._json(403, {"ok": False,
                             "error": "view-only access: only the admin can do that"})
            return None
        return user

    def _length(self):
        try:
            return max(0, min(int(self.headers.get("Content-Length", 0)), MAX_BODY))
        except ValueError:
            return 0

    def _form(self):
        raw = self.rfile.read(self._length()).decode(errors="replace")
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}

    def _json_body(self):
        length = self._length()
        if length <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode() or "{}")
            return data if isinstance(data, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/healthz":
            if self._is_funnel():
                # Public liveness only: no version or allowlist counts.
                return self._json(200, {"ok": True})
            try:
                version = open(os.path.join(BASE, "VERSION")).read().strip()
            except OSError:
                version = "unknown"
            roles = [p["role"] for p in AUTH.allowlist.values()]
            return self._json(200, {
                "ok": True, "version": version, "auth_mode": AUTH_MODE,
                "sms_mode": SMS_MODE if AUTH_MODE == "sms" else "dormant",
                "stream": "go2rtc" if effective_go2rtc_url() else "stub",
                "video": (["webrtc-tailnet", "hls", "mjpeg-fallback"]
                          if effective_go2rtc_url() else []),
                "allowlist": {"viewers": roles.count("viewer"),
                              "admins": roles.count("admin")}})
        if path == "/":
            user = self._user()
            if user:
                return self._send(200, PAGE.format(body=viewer_body(user, public=self._is_funnel())))
            body = ("<h1>Porch Camera</h1><p>Enter your phone number and we'll "
                    "text you a sign-in code.</p>"
                    "<form method='post' action='/request-code'>"
                    "<input name='phone' type='tel' autocomplete='tel' "
                    "placeholder='(616) 555-0100' required>"
                    "<button class='wide'>Text me a code</button></form>")
            return self._send(200, PAGE.format(body=body))
        if path == "/stream":
            if not self._user():
                return self._send(401, "login required", "text/plain")
            stream_url = effective_go2rtc_url()
            if not stream_url:
                return self._send(503, "camera not installed yet (stub)", "text/plain")
            try:
                resp = urllib.request.urlopen(stream_url, timeout=10)
            except Exception as exc:  # noqa: BLE001
                return self._send(502, f"stream unavailable: {exc}", "text/plain")
            # Relay the MJPEG feed chunk by chunk; it never ends, so
            # buffering the whole body would hang the page forever.
            self.send_response(200)
            self.send_header("Content-Type",
                             resp.headers.get("Content-Type",
                                              "application/octet-stream"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self._security_headers()
            self.end_headers()
            try:
                while True:
                    chunk = resp.read1(65536) if hasattr(resp, "read1") \
                        else resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                resp.close()
        if path in ("/video.m3u8", "/hls/playlist.m3u8", "/hls/segment.ts"):
            if not self._user():
                return self._send(401, "login required", "text/plain")
            if not effective_go2rtc_url():
                return self._send(503, "camera not installed yet (stub)", "text/plain")
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if path == "/video.m3u8":
                upstream = GO2RTC_API + "/api/stream.m3u8?src=porch"
            else:
                sid = query.get("id", [""])[0]
                if not _HLS_ID.match(sid):
                    return self._send(400, "bad stream id", "text/plain")
                if path == "/hls/playlist.m3u8":
                    upstream = f"{GO2RTC_API}/api/hls/playlist.m3u8?id={sid}"
                else:
                    n = query.get("n", [""])[0]
                    if not _HLS_N.match(n):
                        return self._send(400, "bad segment", "text/plain")
                    upstream = f"{GO2RTC_API}/api/hls/segment.ts?id={sid}&n={n}"
            try:
                with urllib.request.urlopen(upstream, timeout=10) as resp:
                    data = resp.read()
                    ctype = resp.headers.get("Content-Type",
                                             "application/octet-stream")
            except Exception as exc:  # noqa: BLE001
                return self._send(502, f"stream unavailable: {exc}", "text/plain")
            if path.endswith(".m3u8"):
                data = rewrite_hls_playlist(data.decode(errors="replace")).encode()
                ctype = "application/vnd.apple.mpegurl"
            return self._send(200, data, ctype)
        if path == "/api/viewers":
            if not self._require_user():
                return
            return self._json(200, AUTH.viewer_snapshot())
        if path == "/api/settings":
            if not self._require_admin():
                return
            settings = dict(DEFAULT_SETTINGS)
            settings.update(AUTH.get_settings())
            return self._json(200, {"ok": True, "settings": settings})
        if path == "/logout":
            if self._is_funnel():
                AUTH.leave(self._cookie_token())
                AUTH.revoke(self._cookie_token())
            else:
                AUTH.leave(TAILNET_TOKEN)
            return self._send(302, "", extra={
                "Location": "/",
                "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
        if path == "/admin":
            # Never on the public Funnel route (its proxy peer is loopback,
            # so a client-address check alone would let the internet in).
            # Tailnet: admin session required in SMS mode; local-only in
            # tailnet mode.
            if self._is_funnel():
                return self._send(403, "admin is tailnet-only", "text/plain")
            sessions = AUTH.list_sessions()
            events = AUTH.recent_events(50)
            snap = AUTH.viewer_snapshot()
            def masked(phone):
                return ("…" + phone[-4:]) if phone else ""
            rows = "".join(
                f"<li>{html.escape(s['name'])} ({html.escape(s['role'])}) — "
                f"{html.escape(masked(s['phone']))}</li>"
                for s in sessions) or "<li>none</li>"
            ev = "".join(
                f"<li>{html.escape(e['kind'])} {html.escape(masked(e['phone']))} "
                f"{html.escape(e['detail'] or '')}</li>" for e in events)
            return self._send(200, PAGE.format(
                body=f"<h1>Admin</h1><p>Viewing now: {snap['active_count']} · "
                     f"Total visits: {snap['total_visits']}</p>"
                     f"<p>Active sessions:</p><ul>{rows}</ul>"
                     f"<p>Recent events:</p><ul>{ev}</ul>"))
        return self._send(404, "not found", "text/plain")

    def do_POST(self):
        path = self.path.split("?")[0]
        if path in ("/request-code", "/verify"):
            if not self._is_funnel():
                return self._send(302, "", extra={"Location": "/"})
            if AUTH_MODE != "sms":
                return self._send(404, "SMS login disabled", "text/plain")
        if path == "/api/presence":
            self._json_body()
            if not self._require_user():
                return
            snap = AUTH.heartbeat(self._token(), self._ip(),
                                  self.headers.get("User-Agent", ""))
            return self._json(200, snap)
        if path == "/api/leave":
            self._json_body()
            if not self._require_user():
                return
            AUTH.leave(self._token())
            return self._json(200, {"ok": True})
        if path == "/api/control":
            data = self._json_body()
            user = self._require_admin()
            if not user:
                return
            action = str(data.get("action", ""))
            mode = str(data.get("mode", "nudge"))
            if action not in CONTROL_ACTIONS or mode not in ("nudge", "start", "stop"):
                return self._json(400, {"ok": False, "error": "unknown control action or mode"})
            if action in ("pan_home", "zoom_in", "zoom_out") and mode != "nudge":
                return self._json(400, {"ok": False, "error": "unknown control action or mode"})
            AUTH.audit("control", user["phone"], self._ip(), f"{action}:{mode}")
            if not CONTROL_URL:
                return self._json(503, {
                    "ok": False,
                    "error": "Admin control accepted, but the camera is not "
                             "wired up yet, so nothing moved."})
            try:
                req = urllib.request.Request(
                    CONTROL_URL, data=json.dumps({"action": action, "mode": mode}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    if resp.status not in (200, 201, 202, 204):
                        raise RuntimeError(f"control service returned {resp.status}")
            except Exception as exc:  # noqa: BLE001
                AUTH.audit("control_failed", user["phone"], self._ip(), str(exc))
                return self._json(502, {"ok": False,
                                        "error": f"Camera control failed: {exc}"})
            return self._json(200, {"ok": True, "message": f"Camera: {action} {mode} sent."})
        if path == "/api/settings":
            data = self._json_body()
            user = self._require_admin()
            if not user:
                return
            updates = {}
            for key, choices in SETTING_CHOICES.items():
                if key in data:
                    value = str(data[key]).strip().lower()
                    if value not in choices:
                        return self._json(400, {"ok": False,
                                                "error": f"invalid {key}"})
                    updates[key] = value
            if not updates:
                return self._json(400, {"ok": False, "error": "no settings supplied"})
            settings = dict(DEFAULT_SETTINGS)
            settings.update(AUTH.set_settings(updates, user["name"]))
            AUTH.audit("settings_changed", user["phone"], self._ip(),
                       ",".join(sorted(updates)))
            return self._json(200, {"ok": True, "settings": settings,
                                    "message": "Settings saved."})
        if path == "/api/webrtc":
            # WebRTC signaling is tailnet-only: the media itself rides UDP
            # to the NUC's tailnet address, which the public Funnel route
            # cannot (and must not) reach. Public viewers get HLS/MJPEG.
            if self._is_funnel():
                return self._json(403, {"ok": False,
                                        "error": "WebRTC is tailnet-only"})
            if not self._require_user():
                return
            if not effective_go2rtc_url():
                return self._json(503, {"ok": False, "error": "camera not installed yet"})
            offer = self.rfile.read(self._length())
            try:
                req = urllib.request.Request(
                    GO2RTC_API + "/api/webrtc?src=porch", data=offer,
                    headers={"Content-Type": "application/sdp"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    answer = resp.read()
            except Exception as exc:  # noqa: BLE001
                return self._json(502, {"ok": False,
                                        "error": f"WebRTC unavailable: {exc}"})
            return self._send(200, answer, "application/sdp")
        form = self._form()
        if path == "/request-code":
            phone = form.get("phone", "")
            status, code = AUTH.request_code(phone, self._ip(), allow_admin=False)
            if status == "ok":
                try:
                    send_sms(normalize_phone(phone), code)
                except Exception as exc:  # noqa: BLE001
                    AUTH.audit("sms_send_failed", normalize_phone(phone), self._ip(), str(exc))
            body = ("<h1>Check your texts</h1><p>If that number is on the list, "
                    "a code is on its way.</p>"
                    "<form method='post' action='/verify'>"
                    f"<input name='phone' type='tel' value='{html.escape(phone)}' required>"
                    "<input name='code' inputmode='numeric' autocomplete='one-time-code' "
                    "placeholder='6-digit code' required>"
                    "<button class='wide'>Sign in</button></form>")
            return self._send(200, PAGE.format(body=body))
        if path == "/verify":
            token = AUTH.verify_code(form.get("phone", ""), form.get("code", ""),
                                     self._ip(), self.headers.get("User-Agent", ""), allow_admin=False)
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
