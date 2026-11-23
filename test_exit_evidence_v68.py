"""Boundary and observation failures that could otherwise create false exits."""
import unittest

from asr_exit_evidence_v68 import date_facts, identity, opening_values, select_bound


class ExitEvidenceTests(unittest.TestCase):
    def test_resumption_is_exclusive_and_target_is_not_replaced(self):
        facts = date_facts(['2020-01-02', '2020-01-03', '2020-01-06'],
            '2020-01-02', '2020-01-06', 'RESUMPTION_EXCLUSIVE', {'2020-01-06'})
        self.assertEqual(facts['first_cached_date_after_target'], '2020-01-03')
        self.assertEqual(facts['cached_dates_inside_confirmed_suspension'], 1)
        self.assertEqual(facts['boundary_cache_relation'], 'FIRST_CACHED_DATE_BEFORE_ANNOUNCED_RESUMPTION')

    def test_confirmed_through_is_not_a_resumption(self):
        facts = date_facts(['2020-01-03', '2020-01-06'], '2020-01-02',
            '2020-01-03', 'CONFIRMED_THROUGH_INCLUSIVE', {'2020-01-03'})
        self.assertEqual(facts['cached_dates_inside_confirmed_suspension'], 1)
        self.assertEqual(facts['cached_date_on_announced_resumption'], '')
        self.assertIn('NO_FORMAL_RESUMPTION', facts['boundary_cache_relation'])

    def test_no_later_quote_stays_missing(self):
        facts = date_facts(['2020-01-02'], '2020-01-02', '2020-01-06', 'RESUMPTION_EXCLUSIVE', set())
        self.assertEqual(facts['first_cached_date_after_target'], '')
        self.assertEqual(facts['boundary_cache_relation'], 'NO_LATER_CACHED_DATE')
        self.assertFalse(facts['cached_date_on_announced_resumption'])

    def test_duplicate_date_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            date_facts(['2020-01-03', '2020-01-03'], '2020-01-02', '2020-01-06', 'RESUMPTION_EXCLUSIVE', set())

    def claim(self):
        return dict(claim_id='c', start_date='2020-01-02', end_date='2020-01-06',
            end_kind='RESUMPTION_EXCLUSIVE', start_time_local='13:00', start_session_local='AFTERNOON')

    def leg(self):
        return dict(signal_date='2020-01-01', symbol='sh600000', leg='exit', exact_benchmark_date='2020-01-03',
            merged_primary_state='PRIMARY_REVIEWED_BOUNDED_SUSPENSION')

    def test_primary_intraday_precision_is_preserved(self):
        leg = self.leg(); c = self.claim()
        b = select_bound(leg, {}, {('sh600000', '2020-01-03'): {'claims': [c]}}, {})
        self.assertEqual(b['exit_start_time_local'], '13:00')
        self.assertEqual(b['exit_start_session_local'], 'AFTERNOON')

    def test_supplement_without_open_proof_cannot_become_a_retry(self):
        leg = dict(self.leg(), merged_primary_state='SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION',
            supplemental_claim_ids='c', supplemental_open_suspension_proven='False')
        with self.assertRaisesRegex(ValueError, 'Unproved'):
            select_bound(leg, {}, {}, {('sh600000', '2020-01-03'): {'claims': [self.claim()]}})

    def test_resumption_day_is_outside_suspension(self):
        leg = dict(self.leg(), exact_benchmark_date='2020-01-06')
        with self.assertRaisesRegex(ValueError, 'outside'):
            select_bound(leg, {}, {('sh600000', '2020-01-06'): {'claims': [self.claim()]}}, {})

    def test_legacy_metadata_stays_distinct_from_a_new_claim(self):
        leg = dict(self.leg(), merged_primary_state='PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE')
        inv = {('sh600000', '2020-01-03'): dict(interval_start='', interval_resume_exclusive='',
            bounded_confirmed_through='2020-01-03')}
        b = select_bound(leg, inv, {}, {})
        self.assertEqual(b['exit_evidence_origin'], 'INHERITED_INVENTORY')
        self.assertEqual(b['exit_claim_id'], '')

    def test_unknown_state_cannot_supply_an_exit_boundary(self):
        with self.assertRaisesRegex(ValueError, 'No audited'):
            select_bound(dict(self.leg(), merged_primary_state='UNKNOWN_EXACT_DATE_REASON'), {}, {}, {})

    def observation(self, price=10.0, suspended=False):
        current = dict(raw_open=price, is_suspended=suspended, is_st=True,
            candidate_interval=True, pit_eligible=None)
        return opening_values(current, {'open': '10', 'preclose': ''},
            {'raw_file': 'f', 'raw_sha256': 'h'}, [])

    def test_positive_open_does_not_certify_limits_or_pit(self):
        r = self.observation()
        self.assertIn('EXECUTION_UNVERIFIED', r['opening_observation_status'])
        self.assertIsNone(r['pit_eligibility_observed'])
        self.assertTrue(r['provider_is_st'])
        self.assertFalse(r['raw_preclose_nonempty'])
        self.assertFalse(r['explicit_limit_fields_available'])

    def test_zero_and_nonfinite_prices_are_not_usable_opens(self):
        for p in [0, None, float('nan'), float('inf')]:
            with self.subTest(p=p):
                self.assertEqual(self.observation(p)['opening_observation_status'], 'NONPOSITIVE_OR_MISSING_RAW_OPEN')

    def test_unknown_or_suspended_provider_row_is_not_executable(self):
        for flag in [None, True]:
            with self.subTest(flag=flag):
                self.assertEqual(self.observation(suspended=flag)['opening_observation_status'], 'PROVIDER_SUSPENDED_OR_UNKNOWN')

    def test_raw_price_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'disagree'):
            self.observation(price=11)

    def test_reuse_identity_distinguishes_signal_and_leg(self):
        r = self.leg()
        self.assertNotEqual(identity(r), identity(dict(r, signal_date='2019-12-31')))
        self.assertNotEqual(identity(r), identity(dict(r, leg='entry')))


if __name__ == '__main__':
    unittest.main()
