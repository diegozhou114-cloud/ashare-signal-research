"""Chronological status gaps must never become implied earlier executable exits."""
import unittest

from asr_provider_followup_v69 import scan, status_lookup


class ProviderFollowupTests(unittest.TestCase):
    days = ['2020-01-02', '2020-01-03', '2020-01-06']

    def lookup(self, flags):
        return {d:dict(provider_row_index=i, provider_tradestatus=f, provider_is_st='0')
                for i, (d, f) in enumerate(zip(self.days, flags)) if f is not None}

    def test_bound_day_cannot_be_selected(self):
        r, t = scan(self.days, '2020-01-02', self.lookup(['1', '0', '1']))
        self.assertEqual(r['first_provider_trade_date'], '2020-01-06')
        self.assertEqual(r['explicit_no_trade_sessions'], 1)
        self.assertEqual(len(t), 2)

    def test_absent_day_before_later_trade_is_retained(self):
        r, t = scan(self.days, '2020-01-01', self.lookup([None, '0', '1']))
        self.assertEqual(r['first_unknown_status_date'], '2020-01-02')
        self.assertEqual(r['followup_state'], 'PROVIDER_TRADE_SEEN_AFTER_UNKNOWN_STATUS_DATES')
        self.assertEqual(t[0]['scan_state'], 'PROVIDER_STATUS_ROW_ABSENT')

    def test_unknown_flag_cannot_be_inferred_as_no_trade(self):
        r, t = scan(self.days, '2020-01-01', self.lookup(['', '1', '0']))
        self.assertEqual(r['unknown_status_sessions'], 1)
        self.assertEqual(t[0]['scan_state'], 'UNKNOWN_PROVIDER_TRADE_FLAG')
        self.assertEqual(r['scanned_sessions'], 2)

    def test_all_no_trade_retains_the_complete_window(self):
        r, t = scan(self.days, '2020-01-01', self.lookup(['0', '0', '0']))
        self.assertEqual(r['followup_state'], 'NO_PROVIDER_TRADE_BY_SNAPSHOT')
        self.assertEqual(r['last_scanned_session'], self.days[-1])
        self.assertEqual(len(t), 3)

    def test_no_trade_with_gaps_stays_unresolved(self):
        r, _ = scan(self.days, '2020-01-01', self.lookup(['0', None, '0']))
        self.assertEqual(r['followup_state'], 'NO_PROVIDER_TRADE_AND_STATUS_GAPS')
        self.assertEqual(r['first_provider_trade_date'], '')

    def test_no_later_session_is_distinct_from_no_trade(self):
        r, t = scan(self.days, '2020-01-06', self.lookup(['0', '0', '0']))
        self.assertEqual(r['followup_state'], 'NO_LATER_BENCHMARK_SESSION')
        self.assertEqual(t, [])

    def test_duplicate_benchmark_session_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            scan(self.days + [self.days[-1]], '2020-01-01', {})

    def payload(self):
        return dict(source='baostock_historical_status', symbol='sh600000', error_code='0',
            fields=['date', 'code', 'tradestatus', 'isST'],
            rows=[['2020-01-02', 'sh.600000', '1', '1']])

    def test_st_flag_does_not_erase_a_trading_observation(self):
        p = status_lookup(self.payload(), 'sh600000')
        r, t = scan(self.days, '2020-01-01', p)
        self.assertEqual(r['first_provider_trade_date'], '2020-01-02')
        self.assertEqual(t[0]['provider_is_st'], '1')

    def test_wrong_security_is_rejected(self):
        p = self.payload(); p['rows'][0][1] = 'sh.600001'
        with self.assertRaisesRegex(ValueError, 'security'):
            status_lookup(p, 'sh600000')

    def test_duplicate_provider_date_is_rejected(self):
        p = self.payload(); p['rows'] *= 2
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            status_lookup(p, 'sh600000')

    def test_failed_response_cannot_supply_status_rows(self):
        p = self.payload(); p['error_code'] = '1'
        with self.assertRaisesRegex(ValueError, 'failed'):
            status_lookup(p, 'sh600000')

    def test_duplicate_schema_field_is_rejected(self):
        p = self.payload(); p['fields'][-1] = 'tradestatus'
        with self.assertRaisesRegex(ValueError, 'schema'):
            status_lookup(p, 'sh600000')


if __name__ == '__main__':
    unittest.main()
