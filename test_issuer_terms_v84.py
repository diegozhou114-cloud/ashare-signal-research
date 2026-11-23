"""Boundary tests for newly registered historical primary-notice discovery."""
import unittest
from datetime import datetime

from asr_issuer_terms_v84 import implementation_notice, validate_page


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(symbol='sz002111', query_start='2026-08-16', query_end='2026-09-30')
        self.row = dict(secCode='002111', announcementId='1234', announcementTime=int(
            datetime.fromisoformat('2026-09-22T00:00:00+08:00').timestamp() * 1000),
            announcementTitle='2026年半年度权益分派实施公告', adjunctUrl='finalpage/2026-09-22/1234.PDF')

    def test_complete_page_and_shanghai_clock(self):
        total, rows = validate_page(dict(totalAnnouncement=1, announcements=[self.row]), self.case, 1, 30, set())
        self.assertEqual((total, rows[0]['published_date']), (1, '2026-09-22'))
        self.assertTrue(implementation_notice(rows[0]))

    def test_no_partial_empty_or_duplicate_pages(self):
        for body, previous in [(dict(totalAnnouncement=2, announcements=[self.row]), set()),
                               (dict(totalAnnouncement=1, announcements=[]), set()),
                               (dict(totalAnnouncement=1, announcements=[self.row]), {'1234'})]:
            with self.assertRaises(ValueError):
                validate_page(body, self.case, 1, 30, previous)

    def test_wrong_identity_date_and_path_rejected(self):
        for change in [dict(secCode='002112'), dict(announcementTime=0),
                       dict(adjunctUrl='//another.example/1234.PDF')]:
            with self.assertRaises(ValueError):
                validate_page(dict(totalAnnouncement=1, announcements=[dict(self.row, **change)]),
                              self.case, 1, 30, set())

    def test_issuance_and_dividend_proposal_are_not_implementation(self):
        self.assertFalse(implementation_notice(dict(title='股权激励实施公告')))
        self.assertFalse(implementation_notice(dict(title='利润分配预案')))


if __name__ == '__main__':
    unittest.main()
