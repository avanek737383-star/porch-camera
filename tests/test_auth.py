import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from auth import Auth, normalize_phone

ALLOW = {"+16165550100": "Dad", "+16165550101": {"name": "Andrew", "role": "admin"},
         "+16165550102": {"name": "Mom", "role": "bogus"}}

class FakeClock:
    def __init__(self): self.t = 1_700_000_000.0
    def __call__(self): return self.t

class TestAuth(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.tmp = tempfile.mktemp(suffix=".db")
        self.auth = Auth(self.tmp, "test-secret", ALLOW, now=self.clock)

    def tearDown(self):
        self.auth.db.close(); os.unlink(self.tmp)

    def test_normalize(self):
        self.assertEqual(normalize_phone("(616) 555-0100"), "+16165550100")
        self.assertEqual(normalize_phone("16165550100"), "+16165550100")
        self.assertIsNone(normalize_phone("123"))

    def test_happy_path_and_session(self):
        status, code = self.auth.request_code("6165550100", "1.2.3.4")
        self.assertEqual(status, "ok"); self.assertEqual(len(code), 6)
        token = self.auth.verify_code("6165550100", code, "1.2.3.4", "ua")
        self.assertTrue(token)
        self.assertEqual(self.auth.session_user(token)["name"], "Dad")
        self.assertEqual(self.auth.session_user(token)["role"], "viewer")
        # code is single-use
        self.assertIsNone(self.auth.verify_code("6165550100", code, "1.2.3.4"))

    def test_not_allowlisted_gets_no_code(self):
        status, code = self.auth.request_code("6165559999", "1.2.3.4")
        self.assertEqual(status, "not_allowed"); self.assertIsNone(code)

    def test_wrong_code_attempts_exhaust(self):
        _, code = self.auth.request_code("6165550100", "1.2.3.4")
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.assertIsNone(self.auth.verify_code("6165550100", wrong, "1.2.3.4"))
        self.assertIsNone(self.auth.verify_code("6165550100", code, "1.2.3.4"))

    def test_code_expires(self):
        _, code = self.auth.request_code("6165550100", "1.2.3.4")
        self.clock.t += 601
        self.assertIsNone(self.auth.verify_code("6165550100", code, "1.2.3.4"))

    def test_rate_limit_per_number_hour(self):
        for _ in range(3):
            self.assertEqual(self.auth.request_code("6165550100", "1.2.3.4")[0], "ok")
        self.assertEqual(self.auth.request_code("6165550100", "1.2.3.4")[0], "rate_limited")
        self.clock.t += 3601
        self.assertEqual(self.auth.request_code("6165550100", "1.2.3.4")[0], "ok")

    def test_session_expiry_and_revoke(self):
        _, code = self.auth.request_code("6165550101", "1.2.3.4")
        token = self.auth.verify_code("6165550101", code, "1.2.3.4")
        self.auth.revoke(token)
        self.assertIsNone(self.auth.session_user(token))
        _, code = self.auth.request_code("6165550101", "1.2.3.4")
        token = self.auth.verify_code("6165550101", code, "1.2.3.4")
        self.clock.t += 30 * 86400 + 1
        self.assertIsNone(self.auth.session_user(token))

    def test_codes_hashed_at_rest(self):
        _, code = self.auth.request_code("6165550100", "1.2.3.4")
        row = self.auth.db.execute("SELECT code_hash FROM codes").fetchone()
        self.assertNotIn(code, row["code_hash"])

    def login(self, phone):
        _, code = self.auth.request_code(phone, "1.2.3.4")
        return self.auth.verify_code(phone, code, "1.2.3.4", "ua")

    def test_roles_fail_closed_to_viewer(self):
        admin = self.login("6165550101")
        self.assertEqual(self.auth.session_user(admin)["role"], "admin")
        bogus = self.login("6165550102")
        self.assertEqual(self.auth.session_user(bogus)["role"], "viewer")

    def test_removed_from_allowlist_kills_session(self):
        token = self.login("6165550100")
        del self.auth.allowlist["+16165550100"]
        self.assertIsNone(self.auth.session_user(token))
        self.assertIsNone(self.auth.heartbeat(token))

    def test_presence_visits_and_snapshot_have_no_phones(self):
        dad = self.login("6165550100")
        snap = self.auth.heartbeat(dad, "1.2.3.4", "ua")
        self.assertEqual(snap["active_count"], 1)
        self.assertEqual(snap["total_visits"], 1)
        self.assertEqual(snap["viewers"][0]["name"], "Dad")
        self.assertEqual(snap["viewers"][0]["viewing_since"], self.clock.t)
        self.assertNotIn("6165550100", str(snap))
        # Same continuous stretch: heartbeat does not recount the visit.
        self.clock.t += 10
        snap = self.auth.heartbeat(dad)
        self.assertEqual(snap["total_visits"], 1)
        # Silence past the gap: a new counted visit, old one closed.
        self.clock.t += 200
        self.assertEqual(self.auth.viewer_snapshot()["active_count"], 0)
        snap = self.auth.heartbeat(dad)
        self.assertEqual(snap["active_count"], 1)
        self.assertEqual(snap["total_visits"], 2)
        self.assertEqual(len(snap["recent_visits"]), 2)
        self.assertFalse(snap["recent_visits"][1]["active"])
        self.auth.leave(dad)
        self.assertEqual(self.auth.viewer_snapshot()["active_count"], 0)
        self.assertEqual(self.auth.viewer_snapshot()["total_visits"], 2)

    def test_settings_round_trip(self):
        self.auth.set_settings({"night_mode": "on"}, "Andrew")
        self.assertEqual(self.auth.get_settings()["night_mode"], "on")


if __name__ == "__main__":
    unittest.main()
