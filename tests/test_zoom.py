import os, unittest
ROOT=os.path.join(os.path.dirname(__file__),"..")
class ZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=open(os.path.join(ROOT,"server.py")).read()
    def test_zoom_buttons_present(self):
        self.assertIn("data-action=\"zoom_in\"",self.server)
        self.assertIn("data-action=\"zoom_out\"",self.server)
    def test_zoom_is_digital_not_camera(self):
        # Tapo has no ONVIF zoom; buttons must scale the video, not POST.
        self.assertIn("setZoom(zoomLevel*",self.server)
        self.assertIn("scale(",self.server)
        self.assertIn("Digital zoom",self.server)
    def test_feed_viewport_clips_zoom(self):
        self.assertIn("feed-viewport",self.server)
        self.assertIn("overflow:hidden",self.server)
    def test_drag_pan_and_home_reset(self):
        self.assertIn("clampZoomPan",self.server)
        self.assertIn("pan_home",self.server)
        self.assertIn("zoomLevel=1;zoomX=0;zoomY=0",self.server)
    def test_version(self):
        self.assertEqual(open(os.path.join(ROOT,"VERSION")).read().strip(),"0.4.5")
if __name__=="__main__":unittest.main()
