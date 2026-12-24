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
    def test_tap_nudge_is_small_and_stops(self):
        bodies=[]; old_send=onvif_ptz._send; old_creds=onvif_ptz.read_credentials; old_profile=onvif_ptz.profile_token; old_sleep=onvif_ptz.time.sleep
        onvif_ptz._send=lambda creds,body:bodies.append(body)
        onvif_ptz.read_credentials=lambda:{"CAMERA_PASSWORD":"x"}
        onvif_ptz.profile_token=lambda creds:"profile"
        onvif_ptz.time.sleep=lambda seconds:None
        try:onvif_ptz.do_action("pan_left","nudge")
        finally:
            onvif_ptz._send=old_send;onvif_ptz.read_credentials=old_creds;onvif_ptz.profile_token=old_profile;onvif_ptz.time.sleep=old_sleep
        self.assertIn('x="-0.100"',bodies[0]);self.assertIn("<tptz:Stop>",bodies[1])
        self.assertLess(onvif_ptz.NUDGE_SPEED,onvif_ptz.HOLD_SPEED)
    def test_hold_start_and_release_stop(self):
        self.assertIn('x="0.350"',onvif_ptz._continuous_body("p","pan_right",onvif_ptz.HOLD_SPEED))
        self.assertIn("<tptz:PanTilt>true</tptz:PanTilt>",onvif_ptz._stop_body("p"))
    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):onvif_ptz.do_action("pan_left","explode")
    def test_bind_is_localhost(self):
        self.assertEqual(onvif_ptz.HOST, "127.0.0.1")

if __name__ == "__main__":
    unittest.main()
