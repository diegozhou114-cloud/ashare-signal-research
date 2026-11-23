"""Source-bound new issuer coefficients and unchanged accounting boundaries."""
import ast
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import unittest

import pandas as pd

from derived_rights_settlement_v113 import audited_events as prior_events
from derived_rights_settlement_v119 import DerivedRightsLedger, audited_events, validate_derived


class CompleteRightsTests(unittest.TestCase):
    def prepare(self, event):
        days = pd.bdate_range(pd.Timestamp(event['record_date']) - pd.Timedelta(days=10), periods=45)
        ledger = DerivedRightsLedger(20000, days, [], [event])
        for i, day in enumerate(days[days <= event['record_date']]):
            ledger.on_open(day)
            if not i: ledger.buy(event['symbol'], 700, 10)
            self.assertIsNone(ledger.scope_guard(day, 'RECORD_CLOSE'))
            ledger.on_close()
        return ledger

    def test_new_actual_coefficients_conserve_cash_shares_and_short_tax(self):
        new = audited_events()[2:]
        self.assertEqual({e['symbol'] for e in new}, {'sz002701','sz002475'})
        for e in new:
            with self.subTest(symbol=e['symbol']):
                l = self.prepare(e); l.on_open(e['ex_date'])
                q = int(700 * (1 + D(e['transfer_per_share'])))
                self.assertEqual(l.new_credits[0]['bonus_qty'], 0)
                self.assertEqual(l.new_credits[0]['transfer_qty'], q - 700)
                self.assertEqual(l.quantities(l.physical_lots)[e['symbol']], q)
                self.assertIsNone(l.tax_lots[-1]['acquired'])
                self.assertTrue(l.tax_lots[-1]['tax_age_unknown'])
                l.sell(e['symbol'], q, 5); l.on_close(); l.simulate_tax_debit()
                net = 700 * D(e['announced_net_cash_per_share'])
                tax = 700 * D(e['announced_short_supplement_per_old_share'])
                self.assertEqual(l.cash, D(20000) - 7000 + q * 5 + net - tax)
                self.assertEqual(l.claims[0]['gross'], 700 * D(e['cash_per_share']))
                self.assertEqual(l.claims[0]['tax_paid'], tax)
                self.assertEqual(l.tax_reserve(), 0)
                self.assertFalse(any(l.quantities(l.physical_lots).values()))

    def test_prior_terms_preserved_and_changed_source_payloads_rejected(self):
        self.assertEqual(audited_events()[:2], prior_events())
        for e in audited_events():
            self.assertEqual(validate_derived(e), e)
        for field, value in [('cash_per_share','0'),('credit_date','2014-05-22'),
            ('actual_tax_debit_verified',True),('new_share_tax_age_verified',True)]:
            e = deepcopy(audited_events()[2]); e[field] = value
            with self.assertRaises(ValueError): validate_derived(e)
        e = deepcopy(audited_events()[2]); e['derived_zero_component']['literal_zero'] = True
        with self.assertRaises(ValueError): validate_derived(e)

    def test_new_events_keep_partial_sale_rebuy_and_short_domain_guards(self):
        for e in audited_events()[2:]:
            l = self.prepare(e); l.on_open(e['ex_date'])
            before = (l.cash,deepcopy(l.physical_lots),deepcopy(l.claims))
            with self.assertRaisesRegex(ValueError,'PARTIAL'): l.sell(e['symbol'],100,5)
            self.assertEqual((l.cash,l.physical_lots,l.claims),before)
            acquired = l.tax_lots[0]['acquired']; boundary = acquired + pd.DateOffset(months=1)
            self.assertIsNone(l.scope_guard(boundary,'PRE_OPEN'))
            self.assertEqual(l.scope_guard(boundary + pd.Timedelta(days=1),'PRE_OPEN')['reason'], 'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')
            l.sell(e['symbol'],l.quantities(l.physical_lots)[e['symbol']],5)
            with self.assertRaisesRegex(ValueError,'SAME_DAY_REBUY'): l.buy(e['symbol'],100,5)

    def test_frozen_execution_and_extraction_differ_only_in_ledger_import(self):
        root = Path(__file__).resolve().parent
        self.assertEqual((root / 'physical_replay_v119.py').read_text(), (root / 'physical_replay_v113.py').read_text().replace('from derived_rights_settlement_v113 import','from derived_rights_settlement_v119 import'))
        def functions(file):
            return {n.name:ast.dump(n) for n in ast.parse((root / file).read_text()).body if isinstance(n,ast.FunctionDef)}
        self.assertEqual(functions('deferred_sleeve_v119.py'),functions('asr_deferred_sleeves_v95a.py'))


if __name__ == '__main__': unittest.main(verbosity=2)
