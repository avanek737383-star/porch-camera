"""Porch Camera auth core: allowlist SMS codes, sessions, rate limits, audit.

Pure stdlib. All state in one SQLite file. Codes and session tokens are
stored only as HMAC-SHA256 hashes keyed by a server secret.
"""
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time

CODE_TTL = 600          # 10 minutes
CODE_MAX_ATTEMPTS = 5
SESSION_TTL = 30 * 86400
PER_NUMBER_HOUR = 3
PER_NUMBER_DAY = 10
PER_IP_HOUR = 10
GLOBAL_DAY = 30
ACTIVE_WINDOW = 35       # seconds since heartbeat = currently viewing
VISIT_GAP = 90           # longer silence starts a new visit
ROLES = ("viewer", "admin")


def normalize_phone(raw):
    digits = "".join(c for c in str(raw) if c.isdigit())
    if len(digits) == 10:
        digits = "1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def normalize_profile(value):
    """Allowlist values may be "Name" (viewer) or {"name":..., "role":...}.

    Anything unrecognized fails closed to viewer; admin must be explicit.
    """
    if isinstance(value, dict):
        name = str(value.get("name") or "Family").strip() or "Family"
        role = str(value.get("role") or "viewer").strip().lower()
    else:
        name = str(value or "Family").strip() or "Family"
        role = "viewer"
    if role not in ROLES:
        role = "viewer"
    return {"name": name, "role": role}


class Auth:
    def __init__(self, db_path, secret, allowlist, now=time.time):
        """allowlist: dict normalized_phone -> name or {name, role}."""
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.allowlist = {phone: normalize_profile(v) for phone, v in dict(allowlist).items()}
        self.now = now
        self._lock = threading.RLock()
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS codes(
              phone TEXT PRIMARY KEY, code_hash TEXT, expires REAL,
              attempts INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sessions(
              token_hash TEXT PRIMARY KEY, phone TEXT, name TEXT,
              created REAL, expires REAL, ip TEXT, ua TEXT);
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT,
              phone TEXT, ip TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS visits(
              id INTEGER PRIMARY KEY AUTOINCREMENT, session_hash TEXT,
              phone TEXT, name TEXT, role TEXT, started_at REAL,
              last_seen_at REAL, ended_at REAL, ip TEXT, ua TEXT);
            CREATE INDEX IF NOT EXISTS visits_session_idx
              ON visits(session_hash, started_at DESC);
            CREATE INDEX IF NOT EXISTS visits_last_seen_idx
              ON visits(last_seen_at DESC);
            CREATE TABLE IF NOT EXISTS settings(
              key TEXT PRIMARY KEY, value TEXT, updated_at REAL, updated_by TEXT);
            """
        )
        self.db.commit()

    def _hash(self, value):
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def audit(self, kind, phone=None, ip=None, detail=""):
        self.db.execute(
            "INSERT INTO events(ts,kind,phone,ip,detail) VALUES(?,?,?,?,?)",
            (self.now(), kind, phone, ip, detail))
        self.db.commit()

    def _count(self, kind, since, phone=None, ip=None):
        q = "SELECT COUNT(*) c FROM events WHERE kind=? AND ts>=?"
        args = [kind, since]
        if phone:
            q += " AND phone=?"; args.append(phone)
        if ip:
            q += " AND ip=?"; args.append(ip)
        return self.db.execute(q, args).fetchone()["c"]

    def request_code(self, raw_phone, ip, allow_admin=True):
        """Returns (status, code_or_None). status: ok|not_allowed|rate_limited|bad_number.
        Caller sends the SMS only on ok. Non-allowlisted never gets a code."""
        phone = normalize_phone(raw_phone)
        if not phone:
            return "bad_number", None
        if phone not in self.allowlist:
            self.audit("code_denied_not_allowlisted", phone, ip)
            return "not_allowed", None
        if not allow_admin and self.allowlist[phone]["role"] == "admin":
            # Public route excludes the admin profile entirely: same
            # generic response, no code ever sent.
            self.audit("code_denied_admin_public", phone, ip)
            return "not_allowed", None
        now = self.now()
        if (self._count("code_sent", now - 3600, phone=phone) >= PER_NUMBER_HOUR
                or self._count("code_sent", now - 86400, phone=phone) >= PER_NUMBER_DAY
                or self._count("code_sent", now - 3600, ip=ip) >= PER_IP_HOUR
                or self._count("code_sent", now - 86400) >= GLOBAL_DAY):
            self.audit("code_rate_limited", phone, ip)
            return "rate_limited", None
        code = f"{secrets.randbelow(1000000):06d}"
        self.db.execute(
            "INSERT OR REPLACE INTO codes(phone,code_hash,expires,attempts) VALUES(?,?,?,0)",
            (phone, self._hash(phone + ":" + code), now + CODE_TTL))
        self.db.commit()
        self.audit("code_sent", phone, ip)
        return "ok", code

    def verify_code(self, raw_phone, code, ip, ua="", allow_admin=True):
        """Returns session token or None."""
        phone = normalize_phone(raw_phone)
        if not phone or phone not in self.allowlist:
            return None
        if not allow_admin and self.allowlist[phone]["role"] == "admin":
            self.audit("verify_denied_admin_public", phone, ip)
            return None
        row = self.db.execute("SELECT * FROM codes WHERE phone=?", (phone,)).fetchone()
        if not row or self.now() > row["expires"] or row["attempts"] >= CODE_MAX_ATTEMPTS:
            self.audit("verify_failed", phone, ip, "no/expired/exhausted code")
            return None
        candidate = self._hash(phone + ":" + str(code).strip())
        if not hmac.compare_digest(candidate, row["code_hash"]):
            self.db.execute("UPDATE codes SET attempts=attempts+1 WHERE phone=?", (phone,))
            self.db.commit()
            self.audit("verify_failed", phone, ip, "wrong code")
            return None
        self.db.execute("DELETE FROM codes WHERE phone=?", (phone,))
        token = secrets.token_urlsafe(32)
        now = self.now()
        self.db.execute(
            "INSERT INTO sessions(token_hash,phone,name,created,expires,ip,ua) VALUES(?,?,?,?,?,?,?)",
            (self._hash(token), phone, self.allowlist[phone]["name"], now, now + SESSION_TTL, ip, ua[:200]))
        self.db.commit()
        self.audit("login", phone, ip)
        return token

    def session_user(self, token):
        if not token:
            return None
        row = self.db.execute(
            "SELECT * FROM sessions WHERE token_hash=?", (self._hash(token),)).fetchone()
        if not row or self.now() > row["expires"]:
            return None
        profile = self.allowlist.get(row["phone"])
        if not profile:
            return None  # removed from allowlist: session dies immediately
        return {"phone": row["phone"], "name": profile["name"],
                "role": profile["role"], "created": row["created"]}

    def admin_profile(self):
        for phone, profile in self.allowlist.items():
            if profile["role"] == "admin":
                return phone, profile
        return None, {"name": "Andrew", "role": "admin"}

    def ensure_session(self, token, phone):
        """Create/refresh a session row for a server-held token (the
        tailnet implicit-admin session). Token itself stays server-side
        in a mode-600 file; only its hash is stored here."""
        if not token or phone not in self.allowlist:
            return False
        now = self.now()
        with self._lock:
            self.db.execute(
                "INSERT OR REPLACE INTO sessions"
                "(token_hash,phone,name,created,expires,ip,ua) "
                "VALUES(?,?,?,?,?,?,?)",
                (self._hash(token), phone, self.allowlist[phone]["name"],
                 now, now + SESSION_TTL, "tailnet", "tailnet-implicit"))
            self.db.commit()
        return True

    def heartbeat(self, token, ip=None, ua=""):
        """Record presence for an authenticated session; return snapshot.

        A visit is one continuous viewing stretch for one session. A
        heartbeat after VISIT_GAP seconds of silence closes the old visit
        at its last heartbeat and starts (and counts) a new one, so the
        persistent total is a ticketing-style count of viewing visits.
        """
        user = self.session_user(token)
        if not user:
            return None
        now = self.now()
        session_hash = self._hash(token)
        with self._lock:
            row = self.db.execute(
                "SELECT * FROM visits WHERE session_hash=? AND ended_at IS NULL "
                "ORDER BY started_at DESC LIMIT 1", (session_hash,)).fetchone()
            if row and now - row["last_seen_at"] <= VISIT_GAP:
                self.db.execute(
                    "UPDATE visits SET last_seen_at=?, name=?, role=?, ip=?, ua=? WHERE id=?",
                    (now, user["name"], user["role"], ip, (ua or "")[:200], row["id"]))
            else:
                if row:
                    self.db.execute(
                        "UPDATE visits SET ended_at=last_seen_at WHERE id=?", (row["id"],))
                self.db.execute(
                    "INSERT INTO visits(session_hash,phone,name,role,started_at,"
                    "last_seen_at,ended_at,ip,ua) VALUES(?,?,?,?,?,?,NULL,?,?)",
                    (session_hash, user["phone"], user["name"], user["role"],
                     now, now, ip, (ua or "")[:200]))
                self.audit("visit_started", user["phone"], ip, user["role"])
            self.db.commit()
        return self.viewer_snapshot()

    def leave(self, token):
        if not token:
            return
        with self._lock:
            self.db.execute(
                "UPDATE visits SET ended_at=? WHERE session_hash=? AND ended_at IS NULL",
                (self.now(), self._hash(token)))
            self.db.commit()

    def viewer_snapshot(self, recent_limit=20):
        """Live viewers + persistent visit totals. Never includes phones."""
        now = self.now()
        active_rows = self.db.execute(
            "SELECT phone,name,role,started_at,last_seen_at FROM visits "
            "WHERE ended_at IS NULL AND last_seen_at>=? ORDER BY started_at ASC",
            (now - ACTIVE_WINDOW,)).fetchall()
        people = {}
        for r in active_rows:
            person = people.get(r["phone"])
            if person is None:
                people[r["phone"]] = {
                    "name": r["name"], "role": r["role"],
                    "viewing_since": r["started_at"],
                    "last_seen_at": r["last_seen_at"], "sessions": 1}
            else:
                person["viewing_since"] = min(person["viewing_since"], r["started_at"])
                person["last_seen_at"] = max(person["last_seen_at"], r["last_seen_at"])
                person["sessions"] += 1
        total = self.db.execute("SELECT COUNT(*) c FROM visits").fetchone()["c"]
        recent = []
        for r in self.db.execute(
                "SELECT name,role,started_at,last_seen_at,ended_at FROM visits "
                "ORDER BY started_at DESC LIMIT ?", (recent_limit,)):
            recent.append({
                "name": r["name"], "role": r["role"],
                "started_at": r["started_at"], "last_seen_at": r["last_seen_at"],
                "ended_at": r["ended_at"],
                "active": bool(r["ended_at"] is None and r["last_seen_at"] >= now - ACTIVE_WINDOW)})
        viewers = sorted(people.values(), key=lambda v: v["viewing_since"])
        return {"active_count": len(viewers), "active_sessions": len(active_rows),
                "viewers": viewers, "total_visits": total,
                "recent_visits": recent, "server_time": now}

    def get_settings(self):
        rows = self.db.execute("SELECT key,value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}

    def set_settings(self, values, updated_by):
        now = self.now()
        with self._lock:
            for key, value in values.items():
                self.db.execute(
                    "INSERT INTO settings(key,value,updated_at,updated_by) VALUES(?,?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                    "updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                    (key, str(value), now, updated_by))
            self.db.commit()
        return self.get_settings()

    def revoke(self, token):
        if token:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (self._hash(token),))
            self.db.commit()

    def revoke_all(self, phone):
        cur = self.db.execute("DELETE FROM sessions WHERE phone=?", (phone,))
        self.db.commit()
        self.audit("revoke_all", phone, None, f"{cur.rowcount} sessions")
        return cur.rowcount

    def list_sessions(self):
        out = []
        for r in self.db.execute(
                "SELECT phone,name,created,expires,ip,ua FROM sessions ORDER BY created DESC"):
            item = dict(r)
            profile = self.allowlist.get(item["phone"])
            item["name"] = profile["name"] if profile else item["name"]
            item["role"] = profile["role"] if profile else "removed"
            out.append(item)
        return out

    def recent_events(self, limit=100):
        return [dict(r) for r in self.db.execute(
            "SELECT ts,kind,phone,ip,detail FROM events ORDER BY id DESC LIMIT ?", (limit,))]
