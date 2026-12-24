import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ptz"))
import onvif_ptz

class PtzTests(unittest.TestCase):
    def test_actions_cover_portal_controls(self):
        self.assertEqual(set(onvif_ptz.ACTIONS), {
            "pan_left", "pan_right", "pan_up", "pan_down",
            "zoom_in", "zoom_out"})
    def test_unknown_action_rejected_before_camera(self):
        with self.assertRaises(ValueError):
            # Monkeypatch credential read so no real credential is touched.
            old = onvif_ptz.read_credentials
            onvif_ptz.read_credentials = lambda: {"CAMERA_PASSWORD": "x"}
            old_profile = onvif_ptz.profile_token
            onvif_ptz.profile_token = lambda creds: "profile_1"
            try:
                onvif_ptz.do_action("explode")
            finally:
                onvif_ptz.read_credentials = old
                onvif_ptz.profile_token = old_profile
    def test_bind_is_localhost(self):
        self.assertEqual(onvif_ptz.HOST, "127.0.0.1")

if __name__ == "__main__":
    unittest.main()
