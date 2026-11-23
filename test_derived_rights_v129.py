"""Real issuer coefficients, tax/share conservation and unchanged execution."""
import ast
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import unittest

import pandas as pd

from derived_rights_settlement_v119 import audited_events as prior_events
from derived_rights_settlement_v129 import DerivedRightsLedger, audited_events, new_events, validate_new


class CompleteRightsTests(unittest.TestCase):
    def prepare(self, event):
        days = pd.bdate_range(pd.Timestamp(event['record_date'])-pd.Timedelta(days=10), periods=45)
        mixed = bool(event.get('literal_mixed_coefficients'))
        ledger = DerivedRightsLedger(20000, days, [] if mixed else [event], [event] if mixed else [])
        for i,day in enumerate(days[days <= event['record_date']]):
            ledger.on_open(day)
            if not i: ledger.buy(event['symbol'],700,10)
            self.assertIsNone(ledger.scope_guard(day,'RECORD_CLOSE'));ledger.on_close()
        return ledger

    def test_source_bound_cash_shares_and_short_tax_conserve(self):
        for e in new_events():
            with self.subTest(symbol=e['symbol']):
                ledger = self.prepare(e);ledger.on_open(e['ex_date'])
                qty = int(700*(1+D(e['transfer_per_share'])))
                self.assertEqual(ledger.quantities(ledger.physical_lots)[e['symbol']],qty)
                if e.get('literal_mixed_coefficients'):
                    self.assertEqual(ledger.new_credits[0]['transfer_qty'],1050)
                    self.assertEqual(ledger.new_credits[0]['bonus_qty'],0)
                    self.assertTrue(ledger.tax_lots[-1]['tax_age_unknown'])
                else:
                    self.assertNotIn('credit_date',e);self.assertNotIn('first_trading_date',e)
                    self.assertEqual(ledger.new_credits,[])
                ledger.sell(e['symbol'],qty,5);ledger.on_close();ledger.simulate_tax_debit()
                net,tax = (700*D(e[k]) for k in ('announced_net_cash_per_share','announced_short_supplement_per_old_share'))
                self.assertEqual(ledger.cash,D(20000)-7000+qty*5+net-tax)
                self.assertEqual(ledger.claims[0]['gross'],700*D(e['cash_per_share']))
                self.assertEqual(ledger.claims[0]['tax_paid'],tax)
                self.assertEqual(ledger.tax_reserve(),0)
                self.assertFalse(any(ledger.quantities(ledger.physical_lots).values()))

    def test_legacy_payloads_preserved_and_mutations_rejected(self):
        self.assertEqual(audited_events()[:4],prior_events())
        for e in new_events():
            self.assertEqual(validate_new(e),e)
            for field,value in [('cash_per_share','0'),('original_signal_pit_available',True),('actual_cash_credit_verified',True),('complete_evidence_latest_publication','2014-01-01')]:
                changed=deepcopy(e);changed[field]=value
                with self.assertRaises(ValueError): validate_new(changed)
        e = next(e for e in new_events() if e['symbol']=='sz000055');changed=deepcopy(e);changed['credit_date']=e['ex_date']
        with self.assertRaises(ValueError): DerivedRightsLedger(20000,pd.bdate_range('2015-05-20',periods=30),[changed])

    def test_transfer_keeps_partial_sale_rebuy_and_short_domain_guards(self):
        e=next(e for e in new_events() if e['symbol']=='sz002665');ledger=self.prepare(e);ledger.on_open(e['ex_date'])
        before=(ledger.cash,deepcopy(ledger.physical_lots),deepcopy(ledger.claims))
        with self.assertRaisesRegex(ValueError,'PARTIAL'): ledger.sell(e['symbol'],100,5)
        self.assertEqual((ledger.cash,ledger.physical_lots,ledger.claims),before)
        boundary=ledger.tax_lots[0]['acquired']+pd.DateOffset(months=1)
        self.assertIsNone(ledger.scope_guard(boundary,'PRE_OPEN'))
        self.assertEqual(ledger.scope_guard(boundary+pd.Timedelta(days=1),'PRE_OPEN')['reason'],'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')
        ledger.sell(e['symbol'],1750,5)
        with self.assertRaisesRegex(ValueError,'SAME_DAY_REBUY'): ledger.buy(e['symbol'],100,5)

    def test_execution_and_input_extraction_unchanged(self):
        root=Path(__file__).resolve().parent
        self.assertEqual((root/'physical_replay_v129.py').read_text(),(root/'physical_replay_v119.py').read_text().replace('from derived_rights_settlement_v119 import','from derived_rights_settlement_v129 import'))
        def selected(file):
            return {n.name:ast.dump(n) for n in ast.parse((root/file).read_text()).body
                if isinstance(n,ast.FunctionDef) and n.name in ('execute','no_trade_fact')}
        self.assertEqual(len(selected('deferred_sleeve_v129.py')),2)
        self.assertEqual(selected('deferred_sleeve_v129.py'),selected('deferred_sleeve_v119.py'))


if __name__ == '__main__': unittest.main(verbosity=2)
