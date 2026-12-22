import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from auth import Auth, normalize_phone

ALLOW = {"+16165550100": "Test Mom", "+16165550101": "Test Dad"}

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
        self.assertEqual(self.auth.session_user(token)["name"], "Test Mom")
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

if __name__ == "__main__":
    unittest.main()
