"""Porch Camera auth core: allowlist SMS codes, sessions, rate limits, audit.

Pure stdlib. All state in one SQLite file. Codes and session tokens are
stored only as HMAC-SHA256 hashes keyed by a server secret.
"""
import hashlib
import hmac
import secrets
import sqlite3
import time

CODE_TTL = 600          # 10 minutes
CODE_MAX_ATTEMPTS = 5
SESSION_TTL = 30 * 86400
PER_NUMBER_HOUR = 3
PER_NUMBER_DAY = 10
PER_IP_HOUR = 10
GLOBAL_DAY = 30


def normalize_phone(raw):
    digits = "".join(c for c in str(raw) if c.isdigit())
    if len(digits) == 10:
        digits = "1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


class Auth:
    def __init__(self, db_path, secret, allowlist, now=time.time):
        """allowlist: dict normalized_phone -> display name."""
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.allowlist = dict(allowlist)
        self.now = now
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

    def request_code(self, raw_phone, ip):
        """Returns (status, code_or_None). status: ok|not_allowed|rate_limited|bad_number.
        Caller sends the SMS only on ok. Non-allowlisted never gets a code."""
        phone = normalize_phone(raw_phone)
        if not phone:
            return "bad_number", None
        if phone not in self.allowlist:
            self.audit("code_denied_not_allowlisted", phone, ip)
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

    def verify_code(self, raw_phone, code, ip, ua=""):
        """Returns session token or None."""
        phone = normalize_phone(raw_phone)
        if not phone or phone not in self.allowlist:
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
            (self._hash(token), phone, self.allowlist[phone], now, now + SESSION_TTL, ip, ua[:200]))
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
        return {"phone": row["phone"], "name": row["name"], "created": row["created"]}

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
        return [dict(r) for r in self.db.execute(
            "SELECT phone,name,created,expires,ip,ua FROM sessions ORDER BY created DESC")]

    def recent_events(self, limit=100):
        return [dict(r) for r in self.db.execute(
            "SELECT ts,kind,phone,ip,detail FROM events ORDER BY id DESC LIMIT ?", (limit,))]
