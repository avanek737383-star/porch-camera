import os, sys, unittest, xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "recorder"))
import recorder as r

class TestRecorder(unittest.TestCase):
    def test_parse_people_event(self):
        xml = """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
        xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2" xmlns:tt="http://www.onvif.org/ver10/schema">
        <s:Body><wsnt:NotificationMessage>
        <wsnt:Topic>tns1:RuleEngine/PeopleDetector/People</wsnt:Topic>
        <wsnt:Message><tt:Message><tt:Data>
        <tt:SimpleItem Name="IsPeople" Value="true"/></tt:Data></tt:Message></wsnt:Message>
        </wsnt:NotificationMessage></s:Body></s:Envelope>"""
        events = r.parse_events(ET.fromstring(xml))
        self.assertEqual(r.event_state(*events[0]), ("people", True))

    def test_person_triggers_immediately_motion_needs_sustain(self):
        self.assertEqual(r.should_trigger(100, True, False, None, 0), "person")
        self.assertIsNone(r.should_trigger(100, False, True, 95, 0))
        self.assertEqual(r.should_trigger(100, False, True, 85, 0), "motion")
        self.assertIsNone(r.should_trigger(100, False, True, 85, 200))

    def test_clip_end_post_buffer_and_cap(self):
        self.assertFalse(r.clip_should_end(100, 60, 95))   # min length
        self.assertTrue(r.clip_should_end(200, 60, 160))   # 30s quiet
        self.assertTrue(r.clip_should_end(700, 60, 699))   # 10min cap

    def test_prune_retention_and_cap(self):
        now = 100 * 86400
        files = [("/a.mp4", now - 31 * 86400, 10),
                 ("/b.mp4", now - 86400, 60),
                 ("/c.mp4", now - 3600, 60)]
        self.assertEqual(r.prune_plan(files, now, 30, 100), ["/a.mp4", "/b.mp4"])
        self.assertEqual(r.prune_plan(files[1:], now, 30, 1000), [])

    def test_segment_name(self):
        self.assertIsNotNone(r.segment_start("seg-20261224-103700.mp4"))
        self.assertIsNone(r.segment_start("other.mp4"))

if __name__ == "__main__":
    unittest.main()
