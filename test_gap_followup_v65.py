"""Synthetic request-accounting and stop tests; no network is used."""
import json
from pathlib import Path
import tempfile
import unittest

from asr_gap_followup_v65 import ROOT, acquire, selected_tasks
from asr_gap_sources_v60 import sha


def task(index, state='UNATTEMPTED_AFTER_STOP'):
    return dict(index=str(index), symbol='sh600000', announcement_id=str(index), published_date='2020-01-01',
                title='fixture', url='https://static.cninfo.com.cn/finalpage/2020-01-01/'+str(index)+'.PDF',
                associated_exact_dates='2020-01-02', source_status=state, error='')


class FakeHTTP:
    def __init__(self, directory, fail=False):
        self.directory = directory
        self.directory.mkdir()
        self.calls, self.stopped, self.fail = 0, None, fail

    def request(self, method, url):
        self.calls += 1
        if self.fail:
            raise ValueError('synthetic transport stop')
        path = self.directory/(str(self.calls)+'.bin')
        path.write_bytes(b'%PDF-fixture')
        return path.read_bytes(), dict(file=str(path.relative_to(ROOT)), sha256=sha(path), url=url)


class FollowupTests(unittest.TestCase):
    def test_only_unattempted_tasks_keep_original_order_and_failed_receipt(self):
        pending = [task(1, 'SOURCE_REQUEST_FAILED'), task(2), task(5)]
        original = json.loads(json.dumps(pending))
        self.assertEqual(selected_tasks(pending, [dict(url=task(1)['url'])], 1, 3), [pending[1], pending[2]])
        self.assertEqual(pending, original)

    def test_duplicate_url_rejected(self):
        rows = [task(2), task(3)]; rows[1]['url'] = rows[0]['url']
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            selected_tasks(rows, [], 0, 2)

    def test_original_attempted_url_cannot_be_retried(self):
        with self.assertRaisesRegex(ValueError, 'retried'):
            selected_tasks([task(2)], [dict(url=task(2)['url'])], 1, 2)

    def test_cumulative_cap_cannot_be_extended(self):
        with self.assertRaisesRegex(ValueError, 'cumulative'):
            selected_tasks([task(2), task(3)], [dict(url=task(1)['url'])], 1, 2)

    def test_prior_receipt_count_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError, 'accounting'):
            selected_tasks([task(2)], [], 1, 2)

    def test_original_numeric_order_required(self):
        with self.assertRaisesRegex(ValueError, 'order'):
            selected_tasks([task(5), task(2)], [], 0, 2)

    def test_transport_failure_stops_and_retains_all_remaining_tasks(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'data_research', prefix='v65-test-') as temp:
            data = Path(temp); http = FakeHTTP(data/'http', fail=True)
            result = acquire([task(2), task(3), task(4)], http, data)
            self.assertEqual(http.calls, 1)
            self.assertEqual([r['source_status'] for r in result],
                             ['SOURCE_REQUEST_FAILED', 'UNATTEMPTED_AFTER_SUPPLEMENT_STOP', 'UNATTEMPTED_AFTER_SUPPLEMENT_STOP'])
            self.assertEqual([r['original_index'] for r in result], [2, 3, 4])

    def test_three_consecutive_extraction_failures_stop_without_retry(self):
        def reject(path):
            raise ValueError('synthetic malformed PDF')
        with tempfile.TemporaryDirectory(dir=ROOT/'data_research', prefix='v65-test-') as temp:
            data = Path(temp); http = FakeHTTP(data/'http')
            result = acquire([task(i) for i in range(2, 6)], http, data, extract=reject)
            self.assertEqual(http.calls, 3)
            self.assertEqual(http.stopped, 'CONSECUTIVE_PDF_FAILURES')
            self.assertEqual([r['source_status'] for r in result],
                             ['PDF_UNSUPPORTED_OR_EXTRACTION_FAILED']*3+['UNATTEMPTED_AFTER_SUPPLEMENT_STOP'])

    def test_success_resets_only_consecutive_extraction_failure_counter(self):
        calls = []
        def extract(path):
            calls.append(path)
            if len(calls) in [1, 2, 4, 5]:
                raise ValueError('synthetic malformed PDF')
            return [dict(page=1, text='fixture 停牌')]
        with tempfile.TemporaryDirectory(dir=ROOT/'data_research', prefix='v65-test-') as temp:
            data = Path(temp); http = FakeHTTP(data/'http')
            result = acquire([task(i) for i in range(2, 8)], http, data, extract=extract)
            self.assertEqual(http.calls, 6)
            self.assertIsNone(http.stopped)
            self.assertEqual(sum(r['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED' for r in result), 2)

    def test_existing_checkpoint_directory_cannot_be_restarted(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'data_research', prefix='v65-test-') as temp:
            data = Path(temp); http = FakeHTTP(data/'http', fail=True)
            acquire([task(2)], http, data)
            with self.assertRaises(FileExistsError):
                acquire([task(2)], http, data)
            self.assertEqual(http.calls, 1)


if __name__ == '__main__':
    unittest.main()
