"""Event identity, suspension and term boundaries; no network or PnL selection."""
from copy import deepcopy
import json
import unittest

import pandas as pd

from asr_actions_v13 import REVIEW, canonicalize, date_supported, identity_evidence, term_gate, validate_terms, verify_review
from asr_collect_actions_v13 import DATA


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(symbol='sh600001',factor_observed_date='2020-06-05',ex_date='2020-06-03',record_date='2020-06-02')
        self.event['action_type'] = 'capital_transfer'
        self.bars = pd.DataFrame(dict(date=pd.to_datetime(['2020-06-01','2020-06-05']),adjust_factor=[1.,2.]))
        self.sessions = pd.bdate_range('2020-06-01','2020-06-05')
        self.status = pd.DataFrame(dict(date=self.sessions.strftime('%Y-%m-%d'),code=['sh.600001']*5,tradestatus=['1','0','0','0','1']))
        self.factors = pd.DataFrame([dict(code='sh.600001',dividOperateDate='2020-06-03')])

    def check(self):
        return identity_evidence(self.event,self.bars,self.status,self.factors,self.sessions)

    def test_explicit_suspension_maps_true_date(self):
        result = self.check()
        self.assertEqual(result['actual_ex_date'],'2020-06-03')
        self.assertEqual(result['factor_observed_date'],'2020-06-05')
        self.assertEqual(result['suspended_sessions'],3)

    def test_missing_status_is_not_suspension(self):
        self.status = self.status.drop(index=2)
        with self.assertRaisesRegex(ValueError,'Status gap'):self.check()

    def test_missing_traded_bar_is_not_suspension(self):
        self.status.loc[2,'tradestatus'] = '1'
        with self.assertRaisesRegex(ValueError,'not entirely suspended'):self.check()

    def test_wrong_issuer_rejected(self):
        self.status['code'] = 'sz.000001'
        with self.assertRaisesRegex(ValueError,'issuer'):self.check()

    def test_missing_or_ambiguous_effective_factor_rejected(self):
        for dates in [[], ['2020-06-02'], ['2020-06-02','2020-06-03']]:
            self.factors = pd.DataFrame([dict(code='sh.600001',dividOperateDate=d) for d in dates],columns=['code','dividOperateDate'])
            with self.subTest(dates=dates),self.assertRaisesRegex(ValueError,'factor effective'):self.check()

    def test_no_change_and_outside_interval_rejected(self):
        self.bars['adjust_factor'] = 1.
        with self.assertRaisesRegex(ValueError,'transition'):self.check()
        self.bars['adjust_factor'] = [1.,2.];self.event['ex_date'] = '2020-05-29'
        with self.assertRaisesRegex(ValueError,'transition'):self.check()

    def test_duplicate_bars_rejected(self):
        self.bars = pd.concat([self.bars,self.bars.iloc[:1]],ignore_index=True)
        with self.assertRaisesRegex(ValueError,'Duplicate source bar'):self.check()


class CanonicalTests(unittest.TestCase):
    def setUp(self):
        self.catalog = pd.DataFrame([
            dict(symbol='sh600001',ex_date='2020-06-05',record_date=None,factor_change_observed=True,primary_event_verified=False,issues='record_date_unknown'),
            dict(symbol='sh600001',ex_date='2020-06-03',record_date='2020-06-02',factor_change_observed=False,primary_event_verified=True,issues=''),
            dict(symbol='sh600002',ex_date='2020-06-05',record_date='2020-06-04',factor_change_observed=True,primary_event_verified=False,issues='')])
        self.event = dict(symbol='sh600001',factor_observed_date='2020-06-05',ex_date='2020-06-03',record_date='2020-06-02',action_type='capital_transfer',sources=[dict(announcement_id='primary1')])

    def test_alias_merges_once_preserves_primary_and_other_issuer(self):
        original = self.catalog.copy(deep=True)
        result,changes = canonicalize(self.catalog,[self.event])
        self.assertEqual(len(result),2)
        r = result[result.symbol.eq('sh600001')].iloc[0]
        self.assertTrue(r.primary_event_verified)
        self.assertEqual(r.factor_observed_dates,'2020-06-05')
        self.assertEqual(result[result.symbol.eq('sh600002')].iloc[0].ex_date,'2020-06-05')
        self.assertTrue(changes.merged_existing_event.iloc[0])
        pd.testing.assert_frame_equal(original,self.catalog)

    def test_conflicting_primary_date_rejected(self):
        self.catalog.loc[1,'record_date'] = '2020-06-01'
        with self.assertRaisesRegex(ValueError,'conflict'):canonicalize(self.catalog,[self.event])

    def test_wrong_issuer_or_repeated_alias_rejected(self):
        other = dict(self.event,symbol='sz000001')
        for events in [[other],[self.event,self.event]]:
            with self.subTest(events=events),self.assertRaises(ValueError):canonicalize(self.catalog,events)

    def test_duplicate_catalog_rejected(self):
        with self.assertRaisesRegex(ValueError,'Duplicate input'):canonicalize(pd.concat([self.catalog,self.catalog]),[self.event])

    def test_known_record_cannot_be_silently_remapped(self):
        self.catalog.loc[0,'record_date'] = '2020-06-04'
        with self.assertRaisesRegex(ValueError,'unresolved'):canonicalize(self.catalog,[self.event])


class TermTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.review = json.loads(REVIEW.read_text())

    def event(self,ident):
        return deepcopy(next(e for e in self.review['terms'] if e['source']['announcement_id'] == ident))

    def test_per10_conversion_and_gross_quote_both_required(self):
        event = self.event('1203543674');event['cash_per_share'] = '.3'
        with self.assertRaisesRegex(ValueError,'conversion'):validate_terms(event)
        event['cash_per10'] = '3'
        with self.assertRaisesRegex(ValueError,'Gross cash'):validate_terms(event)

    def test_reference_cash_separated_from_actual_entitlement(self):
        event = self.event('1206452473');validate_terms(event)
        self.assertEqual(event['cash_per_share'],'0.0165881')
        self.assertEqual(event['reference_cash_per_share'],'0.016574')
        event['cash_per_share'] = event['reference_cash_per_share'];event['cash_per10'] = '.16574'
        with self.assertRaisesRegex(ValueError,'Gross cash'):validate_terms(event)

    def test_bonus_cannot_be_erased_to_qualify_cash_only(self):
        event = self.event('62339404');event['bonus_per10'] = '0';event['bonus_per_share'] = '0'
        with self.assertRaisesRegex(ValueError,'Stock distribution'):validate_terms(event)
        self.assertIn('bonus_transfer',term_gate(self.event('62339404'))['blockers'])

    def test_early_tax_and_primary_tax_discrepancy_blocked(self):
        gate = term_gate(self.event('62583382'))
        self.assertIn('pre2015',gate['blockers']);self.assertIn('tax_statement_conflict',gate['blockers'])
        self.assertFalse(gate['existing_cash_only_ledger_type_scope'])

    def test_modern_cash_scope_does_not_qualify_continuous_account(self):
        gate = term_gate(self.event('1203543674'))
        self.assertTrue(gate['existing_cash_only_ledger_type_scope'])
        self.assertFalse(gate['continuous_account_qualified'])
        self.assertFalse(gate['account_payment_receipt_verified'])

    def test_a_b_payment_clocks_cannot_be_interchanged(self):
        event = self.event('1207978119');self.assertEqual(event['pay_date'],'2020-07-09')
        event['pay_date'] = '2020-07-13'
        self.assertEqual(event['excluded_b_share_pay_date'],'2020-07-13')
        with self.assertRaisesRegex(ValueError,'excluded B-share'):validate_terms(event)
        event['pay_date'] = '2020-07-09'
        event['share_class'] = 'B'
        with self.assertRaisesRegex(ValueError,'share class'):validate_terms(event)

    def test_future_announcement_and_premature_payment_rejected(self):
        event = self.event('1203543674');event['source']['published_date'] = '2017-05-27'
        with self.assertRaisesRegex(ValueError,'announcement clock'):validate_terms(event)
        event = self.event('1203543674');event['pay_date'] = '2017-05-24'
        with self.assertRaisesRegex(ValueError,'clock'):validate_terms(event)

    def test_date_token_does_not_match_prefix_of_another_day(self):
        event = dict(pay_date='2020-07-01',proofs=[dict(field='pay_date',quote='现金红利将于2020年7月13日划入')])
        self.assertFalse(date_supported(event,'pay_date'))

    @unittest.skipUnless((DATA/'http/manifest.json').exists(),'Local primary PDF cache required')
    def test_rights_cannot_become_free_shares_or_known_listing(self):
        for field,value in [('automatic_free_share_creation',True),('new_share_listing_date','2014-07-07'),('account_subscription_receipt_verified',True)]:
            review = deepcopy(self.review);review['rights_contracts'][0][field] = value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'rights terms'):verify_review(review)

    @unittest.skipUnless((DATA/'http/manifest.json').exists(),'Local primary PDF cache required')
    def test_identity_date_cannot_be_overridden_by_factor_observation(self):
        review = deepcopy(self.review);review['identities'][0]['ex_date'] = review['identities'][0]['factor_observed_date']
        with self.assertRaisesRegex(ValueError,'quotation'):verify_review(review)


if __name__ == '__main__':unittest.main()
