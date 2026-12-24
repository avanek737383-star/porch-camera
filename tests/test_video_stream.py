import os, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
_tmp = tempfile.mkdtemp()
_cred = os.path.join(_tmp, "camera.env")
with open(_cred, "w") as fh:
    fh.write("CAMERA_USER=avanek\nCAMERA_PASSWORD=real-test-password\n")
os.environ.update(PORCH_DB=os.path.join(_tmp, "t.db"),
                  GO2RTC_URL="http://127.0.0.1:1984/api/stream.mjpeg?src=porch",
                  PORCH_CAMERA_ENV=_cred)
sys.path.insert(0, ROOT)
import server  # noqa: E402


class TestVideoStream(unittest.TestCase):
    def setUp(self):
        server.CAMERA_ENV = _cred  # module may be cached by earlier tests

    def test_feed_is_video_element_with_mjpeg_fallback(self):
        tailnet = server.feed_html(public=False)
        self.assertIn("<video", tailnet)
        self.assertIn("data-webrtc='1'", tailnet)
        self.assertIn("id='feedMjpeg'", tailnet)
        public = server.feed_html(public=True)
        self.assertIn("data-webrtc='0'", public)  # no WebRTC publicly
        self.assertIn("/video.m3u8", public)
        self.assertNotIn("Live porch camera feed", tailnet+public)
        self.assertIn("feedMode", tailnet)

    def test_soft_auto_reconnect_on_return(self):
        js = server.VIDEO_JS
        # Returning to the page checks frame progress and re-signals
        # a frozen feed by itself -- never a manual refresh/reload.
        self.assertIn("visibilitychange", js)
        self.assertIn("pageshow", js)
        self.assertIn("online", js)
        self.assertIn("Reconnecting live video", js)
        self.assertIn("connectionState", js)
        self.assertIn("lastProgressAt", js)  # freeze watchdog
        self.assertIn("/stream?r=", js)      # MJPEG cache-bust
        self.assertIn("/video.m3u8?r=", js)  # HLS cache-bust
        self.assertNotIn("location.reload", js)
        self.assertNotIn("Live video (", js)
        # Viewer heartbeat is fresh on return too.
        self.assertIn("visibilitychange", server.VIEWER_JS)

    def test_admin_controls_tap_nudge_hold_stop(self):
        self.assertIn("pointerdown", server.ADMIN_JS)
        self.assertIn("mode:'nudge'", server.ADMIN_JS)
        self.assertIn("mode:'start'", server.ADMIN_JS)
        self.assertIn("mode:'stop'", server.ADMIN_JS)
        self.assertIn("pointercancel", server.ADMIN_JS)

    def test_hls_playlist_rewrite_to_authed_proxy(self):
        master = '#EXTM3U\nhls/playlist.m3u8?id=abc-123\n'
        self.assertIn("/hls/playlist.m3u8?id=abc-123",
                      server.rewrite_hls_playlist(master))
        media = "#EXTM3U\n#EXTINF:0.500,\nsegment.ts?id=abc-123&n=0\n"
        self.assertIn("/hls/segment.ts?id=abc-123&n=0",
                      server.rewrite_hls_playlist(media))

    def test_hls_id_validation_rejects_injection(self):
        self.assertTrue(server._HLS_ID.match("jItwQXG0"))
        self.assertFalse(server._HLS_ID.match("../etc"))
        self.assertFalse(server._HLS_ID.match("a&src=porch_hd"))
        self.assertTrue(server._HLS_N.match("42"))
        self.assertFalse(server._HLS_N.match("1;rm"))


if __name__ == "__main__":
    unittest.main()
