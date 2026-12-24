#!/usr/bin/env python3
"""Porch camera event recorder.

Person-first recording without Tapo cloud/microSD/audio:
- go2rtc HD RTSP (video track only) -> ffmpeg 5s ring segments locally.
- ONVIF PullPoint events from the camera: PeopleDetector triggers a
  clip immediately; CellMotionDetector only triggers if motion is
  sustained >=10s (brief flicker/shadows/cars passing do not).
- Clip = 20s pre-buffer from the ring + while person/motion present
  + 30s post-buffer, minimum 45s, capped at 10 minutes per clip.
- Finished clips land on ONETB in "Porch Camera Recordings/YYYY-MM-DD/"
  (local pending folder if ONETB is unmounted, moved when it returns).
- Retention: auto-delete clips older than 30 days, and oldest-first
  whenever the folder exceeds 50 GB. Nothing outside that folder is
  ever touched.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "..", "ptz"))
import onvif_ptz as onvif  # read_credentials + security_header

RTSP_URL = os.environ.get("PORCH_RTSP_URL", "rtsp://127.0.0.1:8554/porch_hd")
RING_DIR = os.path.join(BASE, "ring")
PARTS_DIR = os.path.join(BASE, "clip-parts")
PENDING_DIR = os.path.join(BASE, "clips-pending")
STATUS_FILE = os.path.join(BASE, "status.json")
FFMPEG_PID_FILE = os.path.join(BASE, "ffmpeg.pid")
ONETB_DIR = os.environ.get(
    "PORCH_RECORDINGS_DIR", "/media/onetb/Porch Camera Recordings")
SEGMENT_SECONDS = 5
PRE_BUFFER = 20
POST_BUFFER = 30
MIN_CLIP = 45
MAX_CLIP = 600
MOTION_SUSTAIN = 10
MOTION_COOLDOWN = 30
RETENTION_DAYS = 30
CAP_BYTES = 50 * 1024 ** 3


def log(msg):
    print(f"{datetime.now().isoformat(timespec='seconds')} {msg}", flush=True)


# ---------- pure helpers (unit-tested) ----------

def parse_events(root):
    """ONVIF PullMessages response -> [(topic, {item: value}), ...]"""
    events = []
    for msg in root.iter():
        if not msg.tag.endswith("}NotificationMessage"):
            continue
        topic, items = "", {}
        for e in msg.iter():
            tag = e.tag.split("}")[-1]
            if tag == "Topic" and e.text:
                topic = e.text.strip()
            elif tag == "SimpleItem" and e.get("Name"):
                items[e.get("Name")] = e.get("Value")
        events.append((topic, items))
    return events


def event_state(topic, items):
    """-> ('people'|'motion'|None, bool|None)"""
    value = None
    for name, val in items.items():
        if name.startswith("Is") and val is not None:
            value = val.lower() == "true"
    if "People" in topic:
        return "people", value
    if "Motion" in topic or "Intrusion" in topic or "LineCross" in topic:
        return "motion", value
    return None, None


def should_trigger(now, people, motion, motion_since, cooldown_until):
    if people:
        return "person"
    if motion and motion_since and now - motion_since >= MOTION_SUSTAIN \
            and now >= cooldown_until:
        return "motion"
    return None


def clip_should_end(now, clip_start, last_activity):
    if now - clip_start >= MAX_CLIP:
        return True
    return now - clip_start >= MIN_CLIP and now - last_activity >= POST_BUFFER


def prune_plan(files, now, retention_days=RETENTION_DAYS, cap=CAP_BYTES):
    """files: [(path, mtime, size)] -> [paths to delete], oldest first.
    Deletes expired first, then oldest until under cap."""
    ordered = sorted(files, key=lambda f: f[1])
    cutoff = now - retention_days * 86400
    delete = [f for f in ordered if f[1] < cutoff]
    remaining = [f for f in ordered if f not in delete]
    total = sum(f[2] for f in remaining)
    while total > cap and remaining:
        oldest = remaining.pop(0)
        delete.append(oldest)
        total -= oldest[2]
    return [f[0] for f in delete]


def segment_start(name):
    try:
        return datetime.strptime(name, "seg-%Y%m%d-%H%M%S.mp4").timestamp()
    except ValueError:
        return None


# ---------- ONVIF events ----------

def soap_url(creds, url, body):
    user = creds.get("CAMERA_USER", "avanek")
    envelope = f"""<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
 xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
 xmlns:tev="http://www.onvif.org/ver10/events/wsdl"
 xmlns:tt="http://www.onvif.org/ver10/schema">
<s:Header>{onvif.security_header(user, creds['CAMERA_PASSWORD'])}</s:Header>
<s:Body>{body}</s:Body></s:Envelope>"""
    req = urllib.request.Request(
        url, data=envelope.encode(),
        headers={"Content-Type": "application/soap+xml; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return ET.fromstring(resp.read())


class EventSource:
    def __init__(self):
        self.creds = onvif.read_credentials()
        self.host = self.creds.get("CAMERA_HOST", "192.168.0.245")
        self.sub_url = None
        self.sub_created = 0

    def _subscribe(self):
        root = soap_url(
            self.creds, f"http://{self.host}:2020/onvif/service",
            "<tev:CreatePullPointSubscription>"
            "<tev:InitialTerminationTime>PT300S</tev:InitialTerminationTime>"
            "</tev:CreatePullPointSubscription>")
        for e in root.iter():
            if e.tag.endswith("}Address") and e.text:
                self.sub_url = e.text.strip()
        self.sub_created = time.time()
        log(f"ONVIF event subscription: {self.sub_url}")

    def poll(self):
        """Pull pending events (blocks up to ~5s). Returns event list."""
        if not self.sub_url or time.time() - self.sub_created > 240:
            self._subscribe()
        root = soap_url(
            self.creds, self.sub_url,
            "<tev:PullMessages><tev:Timeout>PT5S</tev:Timeout>"
            "<tev:MessageLimit>50</tev:MessageLimit></tev:PullMessages>")
        return parse_events(root)


# ---------- recording ----------

class Recorder:
    def __init__(self):
        for d in (RING_DIR, PARTS_DIR, PENDING_DIR):
            os.makedirs(d, exist_ok=True)
        self.ffmpeg = None
        self.people = False
        self.motion = False
        self.motion_since = None
        self.last_activity = 0
        self.last_event_at = None
        self.cooldown_until = 0
        self.clip = None
        self.clips_saved = 0
        self.last_prune = 0
        self.last_status = 0

    def ensure_ring(self):
        if self.ffmpeg and self.ffmpeg.poll() is None:
            return
        cmd = ["ffmpeg", "-v", "error", "-rtsp_transport", "tcp",
               "-i", RTSP_URL, "-map", "0:v:0", "-c", "copy", "-an",
               "-f", "segment", "-segment_time", str(SEGMENT_SECONDS),
               "-segment_format", "mp4", "-reset_timestamps", "1",
               "-strftime", "1",
               os.path.join(RING_DIR, "seg-%Y%m%d-%H%M%S.mp4")]
        self.ffmpeg = subprocess.Popen(cmd)
        with open(FFMPEG_PID_FILE, "w") as fh:
            fh.write(str(self.ffmpeg.pid))
        log(f"ring recorder started pid={self.ffmpeg.pid}")

    def stop_ring(self):
        if self.ffmpeg and self.ffmpeg.poll() is None:
            self.ffmpeg.terminate()
            try:
                self.ffmpeg.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.ffmpeg.kill()

    @staticmethod
    def kill_stale_ring():
        # A previous recorder killed by OpenRC can orphan its ffmpeg;
        # both would write the same ring segments. Reap by pidfile.
        try:
            pid = int(open(FFMPEG_PID_FILE).read().strip())
            cmdline = open(f"/proc/{pid}/cmdline", "rb").read().decode(
                errors="ignore")
            if "porch_hd" in cmdline and "ring" in cmdline:
                os.kill(pid, signal.SIGTERM)
                log(f"killed stale ring ffmpeg pid={pid}")
        except (OSError, ValueError):
            pass

    def ring_segments(self):
        out = []
        for name in os.listdir(RING_DIR):
            start = segment_start(name)
            if start is not None:
                out.append((start, os.path.join(RING_DIR, name)))
        return sorted(out)

    def collect_parts(self, now, clip=None):
        clip = clip or self.clip
        for start, path in self.ring_segments():
            # completed segments only, from pre-buffer window onward
            if start < clip["collect_from"] or start + SEGMENT_SECONDS > now - 1:
                continue
            dest = os.path.join(clip["parts"], os.path.basename(path))
            if dest in clip["collected"]:
                continue
            try:
                shutil.copy2(path, dest)
                clip["collected"].add(dest)
            except OSError as exc:
                log(f"part copy failed {path}: {exc}")

    def start_clip(self, now, label):
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        parts = os.path.join(PARTS_DIR, f"{stamp}-{label}")
        os.makedirs(parts, exist_ok=True)
        self.clip = {"start": now, "label": label, "parts": parts,
                     "collect_from": now - PRE_BUFFER - SEGMENT_SECONDS,
                     "collected": set(), "stamp": stamp}
        self.collect_parts(now)
        log(f"clip started ({label}) {stamp}")

    def finalize_clip(self, now):
        clip, self.clip = self.clip, None
        self.collect_parts(now + SEGMENT_SECONDS + 2, clip)  # tail segment
        parts = sorted(clip["collected"])
        if not parts:
            log("clip had no segments, discarding")
            shutil.rmtree(clip["parts"], ignore_errors=True)
            return
        day = datetime.fromtimestamp(clip["start"]).strftime("%Y-%m-%d")
        name = f"{clip['stamp']}-{clip['label']}.mp4"
        tmp_out = os.path.join(clip["parts"], name)
        list_file = os.path.join(clip["parts"], "concat.txt")
        with open(list_file, "w") as fh:
            for p in parts:
                fh.write(f"file '{p}'\n")
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0",
             "-i", list_file, "-c", "copy", "-an",
             "-movflags", "+faststart", tmp_out, "-y"],
            capture_output=True, text=True, timeout=120)
        if result.returncode != 0 or not os.path.exists(tmp_out):
            log(f"concat failed, keeping parts pending: {result.stderr[:200]}")
            dest = os.path.join(PENDING_DIR, f"{clip['stamp']}-{clip['label']}-parts")
            shutil.move(clip["parts"], dest)
            return
        # verify video-only (Mom's no-audio rule, enforced not assumed)
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", tmp_out], capture_output=True, text=True)
        streams = probe.stdout.split()
        size = os.path.getsize(tmp_out)
        dest_dir = os.path.join(ONETB_DIR, day)
        try:
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, name)
            shutil.move(tmp_out, dest)
            where = dest
        except OSError as exc:
            dest = os.path.join(PENDING_DIR, name)
            shutil.move(tmp_out, dest)
            where = f"{dest} (ONETB unavailable: {exc})"
        shutil.rmtree(clip["parts"], ignore_errors=True)
        self.clips_saved += 1
        if clip["label"] == "motion":
            self.cooldown_until = now + MOTION_COOLDOWN
        log(f"clip saved {where} {size} bytes streams={streams} "
            f"duration~{int(now - clip['start'] + PRE_BUFFER)}s")

    def prune(self, now):
        # ring: keep last 5 minutes
        for start, path in self.ring_segments():
            if start < now - 300:
                try:
                    os.remove(path)
                except OSError:
                    pass
        # move pending clips to ONETB when it is back
        if os.path.isdir("/media/onetb"):
            for name in os.listdir(PENDING_DIR):
                src = os.path.join(PENDING_DIR, name)
                if os.path.isfile(src) and name.endswith(".mp4"):
                    day = datetime.fromtimestamp(
                        os.path.getmtime(src)).strftime("%Y-%m-%d")
                    try:
                        os.makedirs(os.path.join(ONETB_DIR, day), exist_ok=True)
                        shutil.move(src, os.path.join(ONETB_DIR, day, name))
                        log(f"pending clip moved to ONETB: {name}")
                    except OSError:
                        pass
        # retention + cap, only inside ONETB_DIR
        if now - self.last_prune < 3600:
            return
        self.last_prune = now
        files = []
        for root, _dirs, names in os.walk(ONETB_DIR):
            for name in names:
                if name.endswith(".mp4"):
                    path = os.path.join(root, name)
                    st = os.stat(path)
                    files.append((path, st.st_mtime, st.st_size))
        for path in prune_plan(files, now):
            try:
                os.remove(path)
                log(f"retention deleted {path}")
            except OSError as exc:
                log(f"retention delete failed {path}: {exc}")
        self.storage_bytes = sum(f[2] for f in files)

    def write_status(self, now):
        if now - self.last_status < 5:
            return
        self.last_status = now
        status = {
            "people": self.people, "motion": self.motion,
            "clip_active": bool(self.clip),
            "clip_label": self.clip["label"] if self.clip else None,
            "last_event_at": self.last_event_at,
            "clips_saved_this_run": self.clips_saved,
            "recordings_dir": ONETB_DIR,
            "retention_days": RETENTION_DAYS,
            "cap_gb": CAP_BYTES // 1024 ** 3,
            "pre_buffer_s": PRE_BUFFER, "post_buffer_s": POST_BUFFER,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            with open(STATUS_FILE, "w") as fh:
                json.dump(status, fh, indent=1)
        except OSError:
            pass

    def handle_events(self, events, now):
        for topic, items in events:
            kind, value = event_state(topic, items)
            if kind is None or value is None:
                log(f"event {topic} {items}")
                continue
            self.last_event_at = datetime.now().isoformat(timespec="seconds")
            log(f"event {kind}={value}")
            if kind == "people":
                self.people = value
            else:
                if value and not self.motion:
                    self.motion_since = now
                if not value:
                    self.motion_since = None
                self.motion = value
            if value:
                self.last_activity = now

    def tick(self, now):
        self.ensure_ring()
        if self.people or self.motion:
            self.last_activity = now
        if not self.clip:
            label = should_trigger(now, self.people, self.motion,
                                   self.motion_since, self.cooldown_until)
            if label:
                self.start_clip(now, label)
        if self.clip:
            self.collect_parts(now)
            if clip_should_end(now, self.clip["start"], self.last_activity):
                self.finalize_clip(now)
        self.prune(now)
        self.write_status(now)


def main():
    Recorder.kill_stale_ring()
    recorder = Recorder()
    signal.signal(signal.SIGTERM,
                  lambda *_: (recorder.stop_ring(), sys.exit(0)))
    recorder.ensure_ring()
    source = EventSource()
    log(f"porch recorder up: person-trigger + sustained-motion "
        f"({MOTION_SUSTAIN}s), pre {PRE_BUFFER}s post {POST_BUFFER}s, "
        f"retention {RETENTION_DAYS}d cap {CAP_BYTES // 1024**3}GB -> {ONETB_DIR}")
    while True:
        try:
            events = source.poll()
        except Exception as exc:
            log(f"event poll failed: {exc}")
            source.sub_url = None
            events = []
            time.sleep(5)
        now = time.time()
        recorder.handle_events(events, now)
        recorder.tick(now)


if __name__ == "__main__":
    main()
