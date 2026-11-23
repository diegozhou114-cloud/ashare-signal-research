import unittest
from datetime import datetime, timezone

import asr_gap_catalog_v61 as c


class WindowTests(unittest.TestCase):
    def test_union_keeps_all_tasks_and_does_not_mix_securities(self):
        rows = [dict(symbol='sh600000', exact_date=d) for d in ['2013-01-21', '2013-02-04', '2014-02-04']]
        rows += [dict(symbol='sz000001', exact_date='2013-01-21')]
        q = c.merged_queries(rows)
        self.assertEqual(len(q), 3)
        self.assertEqual(q[0]['exact_dates'], ['2013-01-21', '2013-02-04'])
        self.assertEqual(q[0]['query_start'], '2012-12-07')
        self.assertEqual(q[0]['query_end'], '2013-03-21')
        self.assertEqual(c.merged_queries(rows[::-1]), q)
        self.assertEqual(sum(map(lambda r: len(r['exact_dates']), q)), 4)

    def test_duplicate_date_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            c.merged_queries([dict(symbol='sh600000', exact_date='2013-01-21')]*2)


class AliasTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(symbol='sh600301', exact_dates=['2013-01-21'], query_start='2013-01-01', query_end='2013-02-01')
        self.row = dict(secCode='600301', announcementId='100001',
                        announcementTime=int(datetime(2013, 1, 21, tzinfo=timezone.utc).timestamp()*1000),
                        announcementTitle='停牌公告', adjunctUrl='finalpage/2013-01-21/100001.PDF')

    def test_identical_alias_retained_without_inventing_a_second_source(self):
        seen = {}
        total, rows, aliases, raw = c.append_page(dict(totalAnnouncement=2, announcements=[self.row, self.row]),
                                                self.task, 1, None, seen)
        self.assertEqual((total, len(rows), len(aliases), raw), (2, 1, 1, 2))
        self.assertTrue(aliases[0]['all_raw_fields_identical'])

    def test_conflicting_same_id_is_rejected(self):
        other = dict(self.row, announcementTitle='复牌公告')
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            c.append_page(dict(totalAnnouncement=2, announcements=[self.row, other]), self.task, 1, None, {})

    def test_changed_total_and_truncated_page_rejected(self):
        with self.assertRaisesRegex(ValueError, 'total'):
            c.append_page(dict(totalAnnouncement=1, announcements=[self.row]), self.task, 1, 2, {})
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            c.append_page(dict(totalAnnouncement=31, announcements=[self.row]), self.task, 1, None, {})

    def test_empty_directory_remains_empty(self):
        self.assertEqual(c.append_page(dict(totalAnnouncement=0, announcements=None), self.task, 1, None, {}), (0, [], [], 0))


if __name__ == '__main__':
    unittest.main()
