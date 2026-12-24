import os, sys, tempfile, unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
_tmp = tempfile.mkdtemp()
os.environ.update(PORCH_DB=os.path.join(_tmp, "t.db"), GO2RTC_URL="")
sys.path.insert(0, ROOT)
import server  # noqa: E402


class TestDesktopLayout(unittest.TestCase):
    def test_viewer_card_scales_with_window(self):
        page = server.PAGE
        # Signed-in card is no longer phone-width capped; its width is
        # derived from the height a 16:9 frame can use on screen.
        self.assertIn("body:has(.viewer-shell)", page)
        self.assertIn(".card:has(.viewer-shell)", page)
        self.assertIn("calc((100dvh - 6.75rem)*16/9", page)
        # Whole frame always visible, no scroll: one-viewport page,
        # flex stage, feed letterboxes inside the height left over.
        self.assertIn("height:100dvh", page)
        self.assertIn("overflow:hidden", page)
        self.assertIn("object-fit:contain", page)
        self.assertIn("grid-template-rows:minmax(0,1fr)", page)
        # Landscape phones get the compact treatment + admin sidebar.
        self.assertIn(
            "@media(orientation:landscape) and (max-height:600px)", page)
        # Portrait mobile keeps hub clearance at the top.
        self.assertIn(
            "@media(max-width:700px) and (orientation:portrait)", page)
        # Portrait header clears hub Awake/X pills (v0.4.4).
        self.assertIn("max(7rem,calc(env(safe-area-inset-top)", page)
        self.assertNotIn("padding:4.75rem .6rem", page)
        # Login card keeps its narrow width.
        self.assertIn("max-width:34rem", page)

    def test_viewing_log_is_popup_not_inline(self):
        body = server.viewer_body(
            {"name": "Dad", "role": "viewer"}, public=True)
        self.assertIn('class="viewer-shell"', body)
        self.assertIn('class="people-backdrop" id="peoplePanel" hidden',
                      body)
        self.assertIn('role="dialog"', body)
        self.assertIn('id="peopleClose"', body)
        self.assertIn('aria-haspopup="dialog"', body)
        # Log content exists exactly once, inside the popup.
        self.assertEqual(body.count('id="recentVisits"'), 1)
        self.assertGreater(body.index('id="recentVisits"'),
                           body.index('id="peoplePanel"'))
        # No inline expanding panel remains.
        self.assertNotIn('class="panel"', body)

    def test_popup_closes_three_ways(self):
        js = server.VIEWER_JS
        self.assertIn("closeBtn.addEventListener('click'", js)
        self.assertIn("ev.target===panel", js)  # click anywhere else
        self.assertIn("ev.key==='Escape'", js)
        self.assertIn("aria-expanded", js)

    def test_admin_gets_sidebar_shell_public_does_not(self):
        admin = server.viewer_body(
            {"name": "Andrew", "role": "admin"}, public=False)
        self.assertIn("viewer-shell admin-shell", admin)
        public = server.viewer_body(
            {"name": "Dad", "role": "viewer"}, public=True)
        self.assertNotIn("admin-shell", public)
        self.assertIn("Sign out", public)
        # Sign out sits in the top bar, left of the viewer count,
        # and the technical transport label is gone everywhere.
        self.assertLess(public.index("Sign out"),
                        public.index('id="peopleBtn"'))
        self.assertLess(public.index("Sign out"),
                        public.index('id="feedVideo"')
                        if 'id="feedVideo"' in public else len(public))
        self.assertNotIn("Live video (", public)
        self.assertNotIn("Live video (", server.VIDEO_JS)
        # Hidden fallback feed must not stack under the video.
        self.assertIn(".feed[hidden]{{display:none}}", server.PAGE)


if __name__ == "__main__":
    unittest.main()
