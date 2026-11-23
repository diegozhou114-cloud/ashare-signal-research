from copy import deepcopy
import unittest

from asr_suspension_snapshot_v123 import classify_snapshot


def payload(start='2026-11-16 09:30:00', end='2026-11-18 15:00:00'):
    return dict(success=True, result=dict(pages=1, count=1, data=[dict(SECURITY_CODE='605255', SECUCODE='605255.SH',
        SUSPEND_START_TIME=start, SUSPEND_END_TIME=end, PREDICT_RESUME_DATE='2026-11-19 00:00:00')]))


class SuspensionSnapshotTests(unittest.TestCase):
    def state(self, source, day='2026-11-18'):
        return classify_snapshot(source, day, ['sh605255'])[0]['state']

    def test_closed_interval_covers_full_session_but_not_resumption_day(self):
        self.assertEqual(self.state(payload()), 'RECORDED_FULL_DAY_INTERVAL')
        self.assertEqual(self.state(payload(), '2026-11-19'), 'OUTSIDE_DAY_NOT_PROOF_OF_TRADING')

    def test_future_start_returned_for_past_query_is_ignored(self):
        self.assertEqual(self.state(payload('2026-11-19 09:30:00', None)), 'FUTURE_START_IGNORED')

    def test_predicted_resumption_cannot_close_open_interval(self):
        source = payload(end=None)
        self.assertEqual(self.state(source), 'UNKNOWN_END_NOT_ASSUMED_ACTIVE')
        source['result']['data'][0]['PREDICT_RESUME_DATE'] = '2030-01-01 00:00:00'
        self.assertEqual(self.state(source), 'UNKNOWN_END_NOT_ASSUMED_ACTIVE')

    def test_intraday_starts_and_ends_are_not_promoted_to_full_day(self):
        self.assertEqual(self.state(payload(start='2026-11-18 10:30:00')), 'PARTIAL_DAY_INTERVAL_NOT_FULL_DAY')
        self.assertEqual(self.state(payload(end='2026-11-18 10:30:00')), 'PARTIAL_DAY_INTERVAL_NOT_FULL_DAY')

    def test_missing_identity_and_unknown_start_do_not_prove_tradability(self):
        self.assertEqual(self.state(payload(start=None)), 'UNKNOWN_START')
        row = classify_snapshot(payload(), '2026-11-18', ['sh600000'])[0]
        self.assertEqual(row['state'], 'NOT_LISTED_NOT_PROOF_OF_TRADING')
        self.assertFalse(row['absence_proves_trading'])

    def test_truncated_or_duplicate_pages_and_inconsistent_exchange_are_rejected(self):
        for mutation in ('pages', 'count', 'duplicate', 'exchange'):
            source = deepcopy(payload())
            if mutation == 'pages': source['result']['pages'] = 2
            elif mutation == 'count': source['result']['count'] = 2
            elif mutation == 'duplicate':
                source['result']['data'] *= 2; source['result']['count'] = 2
            else: source['result']['data'][0]['SECUCODE'] = '605255.SZ'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.state(source)

    def test_reversed_empty_or_ambiguous_timestamps_and_bad_dates_are_rejected(self):
        for source in [payload(start=''), payload(start='2026-11-20 09:30:00'), payload(end='2026-11-18T15:00:00+08:00')]:
            with self.assertRaises(ValueError): self.state(source)
        for day in ('2026-11-21', '2026-1-1'):
            with self.assertRaises(ValueError): self.state(payload(), day)


if __name__ == '__main__':
    unittest.main(verbosity=2)
