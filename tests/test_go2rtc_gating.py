import os, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
_tmp = tempfile.mkdtemp()
_cred = os.path.join(_tmp, "camera.env")
with open(_cred, "w") as fh:
    fh.write("CAMERA_USER=avanek\nCAMERA_PASSWORD=REPLACE_ME\n")
os.environ.update(PORCH_DB=os.path.join(_tmp, "t.db"),
                  GO2RTC_URL="http://127.0.0.1:1984/api/stream.mjpeg?src=porch",
                  PORCH_CAMERA_ENV=_cred)
sys.path.insert(0, ROOT)
import server  # noqa: E402


class TestGo2rtcGating(unittest.TestCase):
    def test_placeholder_keeps_stub(self):
        self.assertFalse(server.camera_credential_ready())
        self.assertEqual(server.effective_go2rtc_url(), "")
        self.assertIn("stub", server.feed_html())

    def test_real_password_activates(self):
        with open(_cred, "w") as fh:
            fh.write("CAMERA_USER=avanek\nCAMERA_PASSWORD=real-test-value\n")
        try:
            self.assertTrue(server.camera_credential_ready())
            self.assertIn("stream.mjpeg", server.effective_go2rtc_url())
            self.assertIn("/stream", server.feed_html())
        finally:
            with open(_cred, "w") as fh:
                fh.write("CAMERA_USER=avanek\nCAMERA_PASSWORD=REPLACE_ME\n")


if __name__ == "__main__":
    unittest.main()
