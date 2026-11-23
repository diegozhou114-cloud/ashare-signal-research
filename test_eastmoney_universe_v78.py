"""Offline integration checks against the newly audited64-symbol source cache."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from asr_eastmoney_pairs_v78 import ROOT, sha
from asr_eastmoney_universe_v78 import run


class UniverseBoundaryTests(unittest.TestCase):
    def spec(self, directory):
        return dict(frozen_sha256={}, universe='reports_v3/asr_v53/tencent_forward/2026-11-13/universe.json',
                    cache_summary='reports_v3/asr_v78/eastmoney_pairs_20261117/summary.json',
                    cache_audit='reports_v3/asr_v78/eastmoney_pairs_20261117/source_audit.json',
                    cache_directory='data_research/asr_v78/eastmoney_pairs_20261117',
                    start='2025-01-01', end='2026-11-17', maximum_requests=5976,
                    minimum_gap_seconds=.5, consecutive_failure_stop=3,
                    data_directory=str(directory / 'data'), report_directory=str(directory / 'report'))

    def execute(self, directory, spec, session):
        path = directory / 'spec.json'
        path.write_text(json.dumps(spec))
        with patch('asr_eastmoney_universe_v78.current_session'), \
             patch('asr_eastmoney_universe_v78.subprocess.check_output', side_effect=['fake\n', path.read_bytes()]), \
             patch('asr_eastmoney_pairs_v78.requests.Session', return_value=session), \
             patch('asr_eastmoney_pairs_v78.time.sleep'), contextlib.redirect_stdout(io.StringIO()):
            return run(str(path))

    def test_cache_reuse_then_three_failures_stops_without_partial_ranking(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            session = Mock(); session.get.side_effect = requests.Timeout('injected')
            result = self.execute(directory, self.spec(directory), session)
            self.assertEqual(session.get.call_count, 3)
            self.assertEqual(result['halted_reason'], 'THREE_CONSECUTIVE_FAILURES')
            self.assertGreater(result['cached_pairs'], 0)
            self.assertEqual(result['valid_pairs'], result['cached_pairs'])
            self.assertFalse(result['source_complete'])
            self.assertEqual(result['diagnostic_scores'], {})
            self.assertEqual(result['new_full_pool_signal_days'], 0)
            self.assertIsNone(result['qualified_win_rate'])
            self.assertEqual(result['attempted_symbols'] + len(result['unattempted_symbols']), 3052)

    def test_access_restriction_stops_first_new_request(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            session = Mock(); session.get.return_value = Mock(status_code=429, content=b'limited')
            result = self.execute(directory, self.spec(directory), session)
            self.assertEqual(session.get.call_count, 1)
            self.assertEqual(result['halted_reason'], 'ACCESS_RESTRICTION_STOP')
            self.assertFalse(result['source_complete'])

    def test_changed_cache_is_rejected_before_network(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            spec = self.spec(directory)
            summary = json.loads((ROOT / spec['cache_summary']).read_text())
            audit = json.loads((ROOT / spec['cache_audit']).read_text())
            summary['records'][0]['bars_sha256'] = '0' * 64
            cache = directory / 'cache.json'; cache.write_text(json.dumps(summary))
            audit['summary_sha256'] = sha(cache)
            audit_path = directory / 'audit.json'; audit_path.write_text(json.dumps(audit))
            spec.update(cache_summary=str(cache), cache_audit=str(audit_path))
            session = Mock()
            with self.assertRaisesRegex(ValueError, 'cached bars'):
                self.execute(directory, spec, session)
            session.get.assert_not_called()
            self.assertFalse((directory / 'data').exists())

    def test_changed_request_budget_is_rejected_before_network(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            spec = self.spec(directory); spec['maximum_requests'] = 6104
            session = Mock()
            with self.assertRaisesRegex(ValueError, 'budget'):
                self.execute(directory, spec, session)
            session.get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
