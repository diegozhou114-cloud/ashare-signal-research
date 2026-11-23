"""Synthetic evidence tests; no market requests or return-based selection."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import asr_gap_sources_v60 as g


class InventoryTests(unittest.TestCase):
    def test_deduplicate_only_exact_missing_legs(self):
        rows = [dict(symbol='sz002437', exact_benchmark_date='2014-07-07', leg_status=g.MISSING)]*2
        rows += [dict(symbol='sh600000', exact_benchmark_date='2014-07-07', leg_status='QUOTE_PRESENT')]
        self.assertEqual(g.missing_dates(rows), [('sz002437', '2014-07-07')])

    def test_resumption_day_is_not_suspended(self):
        review = dict(intervals=[dict(symbol='sz002437', start_date='2014-07-03', resume_date='2014-07-09')])
        tasks = [('sz002437', d) for d in ('2014-07-02', '2014-07-03', '2014-07-08', '2014-07-09')]
        self.assertEqual([r['exact_date'] for r in g.existing_matches(tasks, review)], ['2014-07-03', '2014-07-08'])

    def test_strata_chronology_and_unknown_only_selection(self):
        tasks = [('sh600002', '2013-01-21'), ('sh600001', '2013-01-21'), ('sz000001', '2013-01-22'),
                 ('sh600001', '2017-01-02'), ('sz000001', '2024-01-02')]
        matched = [dict(symbol='sh600001', exact_date='2013-01-21')]
        result = g.pilot_tasks(tasks, matched)
        self.assertEqual([r['symbol'] for r in result], ['sh600002', 'sz000001', 'sh600001', 'sz000001'])
        self.assertEqual(result[0]['query_start'], '2012-12-07')
        self.assertEqual(result[0]['query_end'], '2013-03-07')
        self.assertEqual(g.pilot_tasks(list(reversed(tasks)), matched), result)


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(symbol='sh600301', query_start='2013-01-01', query_end='2013-02-01', exact_date='2013-01-21')
        ms = int(datetime(2013, 1, 21, tzinfo=timezone.utc).timestamp()*1000)
        self.row = dict(secCode='600301', announcementId='100001', announcementTime=ms,
                        announcementTitle='重大事项停牌公告', adjunctUrl='finalpage/2013-01-21/100001.PDF')

    def payload(self):
        return dict(totalAnnouncement=1, announcements=[deepcopy(self.row)])

    def test_valid_exact_code_directory_and_publication_clock(self):
        total, rows = g.checked_page(self.payload(), self.task, 1)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]['published_date'], '2013-01-21')
        self.assertTrue(g.pdf_selected(rows[0]['title']))

    def test_empty_directory_is_not_trading_evidence(self):
        self.assertEqual(g.checked_page(dict(totalAnnouncement=0, announcements=None), self.task, 1), (0, []))
        self.assertFalse(g.pdf_selected('关于签订日常经营合同的公告'))

    def test_wrong_security_rejected(self):
        p = self.payload(); p['announcements'][0]['secCode'] = '600302'
        with self.assertRaisesRegex(ValueError, 'security'):
            g.checked_page(p, self.task, 1)

    def test_duplicate_or_repeated_page_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            g.checked_page(self.payload(), self.task, 1, seen=['100001'])

    def test_total_changed_rejected(self):
        with self.assertRaisesRegex(ValueError, 'changed'):
            g.checked_page(self.payload(), self.task, 1, total=2)

    def test_truncated_page_rejected(self):
        p = self.payload(); p['totalAnnouncement'] = 31
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            g.checked_page(p, self.task, 1)

    def test_date_outside_window_rejected(self):
        p = self.payload(); p['announcements'][0]['announcementTime'] += 86400000*40
        with self.assertRaisesRegex(ValueError, 'outside'):
            g.checked_page(p, self.task, 1)

    def test_untrusted_pdf_path_rejected(self):
        for value in ('https://another.example/a.pdf', 'finalpage/../../a.pdf', '//another.example/a.pdf'):
            p = self.payload(); p['announcements'][0]['adjunctUrl'] = value
            with self.assertRaisesRegex(ValueError, 'path'):
                g.checked_page(p, self.task, 1)

    def test_corrections_selected_even_without_suspension_title(self):
        self.assertTrue(g.pdf_selected('关于补充说明的公告'))


class HTTPTests(unittest.TestCase):
    def fixture(self, root, status, body):
        class Response:
            status_code = status
            content = body
            url = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
            headers = {}
        return g.PilotHTTP(root, 1, transport=lambda *a, **kw: Response())

    def test_restriction_retained_and_prevents_further_requests(self):
        with tempfile.TemporaryDirectory() as name, patch.object(g, 'ROOT', Path(name)):
            client = self.fixture(Path(name), 429, b'limited')
            with self.assertRaisesRegex(ValueError, 'RESTRICTION'):
                client.request('POST', 'https://www.cninfo.com.cn/new/hisAnnouncement/query')
            self.assertEqual((Path(name)/'http000.bin').read_bytes(), b'limited')
            with self.assertRaisesRegex(ValueError, 'already stopped'):
                client.request('GET', 'https://static.cninfo.com.cn/finalpage/a.pdf')
            self.assertEqual(client.calls, 1)
            self.assertIn('error', json.loads((Path(name)/'http000.json').read_text()))

    def test_redirect_not_followed(self):
        with tempfile.TemporaryDirectory() as name, patch.object(g, 'ROOT', Path(name)):
            with self.assertRaisesRegex(ValueError, 'redirects'):
                self.fixture(Path(name), 302, b'').request('POST', 'https://www.cninfo.com.cn/query')

    def test_validation_with_http_200_is_not_success(self):
        self.assertEqual(g.restricted(200, b'<html>captcha</html>'), 'VALIDATION_RESPONSE')

    def test_budget_and_host_checks_happen_before_transport(self):
        with tempfile.TemporaryDirectory() as name:
            client = g.PilotHTTP(Path(name), 0, transport=lambda *a, **kw: self.fail('Unexpected transport'))
            with self.assertRaisesRegex(ValueError, 'budget'):
                client.request('POST', 'https://www.cninfo.com.cn/query')
            client.maximum = 1
            with self.assertRaisesRegex(ValueError, 'Unapproved'):
                client.request('GET', 'https://query.sse.com.cn/query')
            self.assertEqual(client.calls, 0)


if __name__ == '__main__':
    unittest.main()
