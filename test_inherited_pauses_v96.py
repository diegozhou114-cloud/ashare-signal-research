"""Evidence corruption, opening precision and no-trade classification boundaries."""
from copy import deepcopy
import unittest

import pandas as pd

from asr_inherited_pauses_v96 import ROOT,classify,pause_on,read,validate_facts


class InheritedPauseTests(unittest.TestCase):
    def facts(self):return deepcopy(read(ROOT/'research/asr_v96_source_bindings.json')['facts'])

    def test_real_sources_link_to_nine_intervals(self):
        self.assertEqual(validate_facts(self.facts()),dict(source_documents=18,source_pages=19,quote_spans=20))

    def test_changed_quote_identity_or_bound_is_refused(self):
        for field in ['quote','identity','bound','precision']:
            facts=self.facts()
            if field=='quote':facts[0]['start_proofs'][0]['quote']+='0'
            if field=='identity':facts[0]['symbol']='sh600302'
            if field=='bound':facts[0]['end_date']='2013-01-24'
            if field=='precision':facts[0]['start_precision']='OPEN'
            with self.assertRaises(ValueError):validate_facts(facts)

    def test_date_only_start_and_resumption_never_cover_first_open(self):
        facts=self.facts()
        self.assertIsNone(pause_on(facts,'sh600301','2013-01-16'))
        self.assertIsNotNone(pause_on(facts,'sh600301','2013-01-21'))
        self.assertIsNone(pause_on(facts,'sh600301','2013-01-23'))
        self.assertIsNotNone(pause_on(facts,'sz002081','2013-01-17'))
        self.assertIsNone(pause_on(facts,'sh601599','2016-04-11'))
        self.assertIsNotNone(pause_on(facts,'sh601599','2016-04-12'))

    def test_confirmed_through_does_not_extend_indefinitely(self):
        facts=self.facts()
        self.assertIsNotNone(pause_on(facts,'sz002308','2024-06-14'))
        self.assertIsNone(pause_on(facts,'sz002308','2024-06-15'))

    def fixture(self,side='sell',reason='MISSING_CURRENT_BAR'):
        date='2013-01-21'
        unknown=dict(symbol='sh600301',date=date,reason=reason)
        result=dict(state='UNRESOLVED_DEFERRED_RESET_SLEEVE',unknown_execution_inputs=[unknown],
                    reasons=['EXECUTION_INPUT_UNRESOLVED'],end_physical_shares=0,first_interruption=None,
                    end_cash_cny='199900.00',net_return=None,net_pnl_cny=None,sleeve_positive=None)
        return dict(result=result,orders=[dict(unknown,side=side,filled_qty=0)],
                    equity=[dict(state='KNOWN_DIAGNOSTIC')],claims=[],batches=[dict(net_pnl_cny='-100.00')])

    def test_sell_reclassification_keeps_economic_trace_and_is_cross_anchor_state(self):
        detail=self.fixture();original=deepcopy(detail)
        result,proofs=classify(detail,self.facts(),pd.bdate_range('2013-01-01','2013-01-31'))
        self.assertEqual(detail,original)
        self.assertEqual(result['net_pnl_cny'],'-100.00')
        self.assertEqual(len(proofs),1)
        self.assertFalse(result['sleeve_positive'])

    def test_buy_missingness_and_other_unknown_reasons_stay_null(self):
        for side,reason in [('buy','MISSING_CURRENT_BAR'),('sell','MISSING_ADJUSTED_GAP'),('buy','ENTRY_BAR_MISSING')]:
            result,proofs=classify(self.fixture(side,reason),self.facts(),pd.bdate_range('2013-01-01','2013-01-31'))
            self.assertIsNone(result['net_return']);self.assertFalse(proofs)

    def test_pause_does_not_resolve_unknown_rights_or_remaining_positions(self):
        detail=self.fixture();detail['result']['reasons'].append('ACCOUNT_INTERRUPTED')
        detail['result']['first_interruption']=dict(reason='UNKNOWN_ACTION')
        result,proofs=classify(detail,self.facts(),pd.bdate_range('2013-01-01','2013-01-31'))
        self.assertIsNone(result['net_return']);self.assertEqual(len(proofs),1)
        self.assertEqual(result['reasons'],['ACCOUNT_INTERRUPTED'])


if __name__=='__main__':unittest.main()
