import copy
from datetime import datetime, timezone
import unittest

from asr_rights_discovery_v92 import parse_page, selected, unique_rows


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.query = dict(symbol="sh600637", start="2014-07-15", end="2014-11-30", org_id="gssh0600637")
        self.raw = dict(secCode="600637", announcementId="12345", announcementTime=int(datetime(2014, 7, 18, tzinfo=timezone.utc).timestamp() * 1000), announcementTitle="2013年度利润分配实施公告", adjunctUrl="finalpage/2014-07-18/12345.PDF")
        self.body = dict(totalAnnouncement=1, announcements=[self.raw])

    def test_page_and_deterministic_title_selection(self):
        total, rows = parse_page(self.body, self.query, 1)
        self.assertEqual(total, 1)
        self.assertTrue(selected(rows[0]["title"]))
        self.assertTrue(selected("更正公告"))
        self.assertFalse(selected("简式权益变动报告书"))
        self.assertFalse(selected("2014年年度报告"))

    def test_incomplete_and_changed_total_rejected(self):
        bad = copy.deepcopy(self.body)
        bad["totalAnnouncement"] = 31
        with self.assertRaisesRegex(AssertionError, "Incomplete"):
            parse_page(bad, self.query, 1)
        with self.assertRaisesRegex(AssertionError, "Changed"):
            parse_page(self.body, self.query, 1, 2)

    def test_wrong_issuer_and_clock_rejected(self):
        bad = copy.deepcopy(self.body)
        bad["announcements"][0]["secCode"] = "002655"
        with self.assertRaisesRegex(AssertionError, "Wrong issuer"):
            parse_page(bad, self.query, 1)
        bad = copy.deepcopy(self.query)
        bad["end"] = "2014-07-17"
        with self.assertRaisesRegex(AssertionError, "Outside"):
            parse_page(self.body, bad, 1)

    def test_script_link_retained_but_not_executed(self):
        bad = copy.deepcopy(self.body)
        bad["announcements"][0]["adjunctUrl"] = "finalpage/2014-07-18/cninfo12345.js"
        _, rows = parse_page(bad, self.query, 1)
        self.assertFalse(rows[0]["url"].lower().endswith(".pdf"))
        bad["announcements"][0]["adjunctUrl"] = "https://other.invalid/12345.pdf"
        with self.assertRaisesRegex(AssertionError, "Unsafe"):
            parse_page(bad, self.query, 1)

    def test_conflicting_duplicates_rejected(self):
        _, rows = parse_page(self.body, self.query, 1)
        self.assertEqual(unique_rows(rows + rows)[1], ["12345"])
        bad = copy.deepcopy(rows)
        bad[0]["title"] = "Different document"
        with self.assertRaisesRegex(AssertionError, "Conflicting"):
            unique_rows(rows + bad)


if __name__ == "__main__":
    unittest.main()
