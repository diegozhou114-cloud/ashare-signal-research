"""Hand-calculated cash and wrapper restoration for the newly audited issuer."""
from copy import deepcopy
from decimal import Decimal as D
import unittest
from unittest.mock import patch

import pandas as pd

from derived_rights_settlement_v139 import audited_events as prior_events
from derived_rights_settlement_v143 import DerivedRightsLedger, audited_events, new_events
import deferred_sleeve_v143 as sleeve
import physical_replay_v143 as physical


class ApprovedCashTests(unittest.TestCase):
    def setup_record(self):
        event = new_events()[0]
        days = pd.bdate_range('2013-05-10', '2014-06-30')  # Accounting fixture, not exchange evidence.
        ledger = DerivedRightsLedger(200000, days, [event])
        for i, day in enumerate(days[days <= event['record_date']]):
            ledger.on_open(day)
            if not i: ledger.buy(event['symbol'], 1000, 10)
            ledger.on_close()
        return ledger, days, event

    def test_ordinary_individual_short_cash_and_partial_sales_conserve(self):
        ledger, days, event = self.setup_record()
        claim = ledger.claims[0]
        self.assertEqual((claim['gross'],claim['net_cash'],claim['upfront_tax']), (250,D('237.50'),D('12.50')))
        ledger.on_open(event['ex_date']); self.assertEqual(ledger.cash,190000)
        self.assertEqual(ledger.new_credits,[])
        ledger.sell(event['symbol'],400,10);ledger.on_close();ledger.simulate_tax_debit()
        self.assertEqual(ledger.claims[0]['tax_paid'],15)
        self.assertEqual(ledger.claims[0]['remaining_qty'],600)
        ledger.on_open(days[days.get_loc(pd.Timestamp(event['ex_date']))+1])
        ledger.sell(event['symbol'],600,10);ledger.on_close();ledger.simulate_tax_debit()
        self.assertEqual(ledger.claims[0]['tax_paid'],D('37.50'))
        self.assertEqual(ledger.cash,200200);self.assertEqual(ledger.tax_reserve(),0)

    def test_natural_medium_and_long_cash_tax_remain_inherited(self):
        for period, expected in [('MEDIUM',D('200225')),('LONG',D('200237.50'))]:
            with self.subTest(period=period):
                ledger, days, event = self.setup_record();acquired=ledger.tax_lots[0]['acquired']
                bound=acquired+(pd.DateOffset(months=2) if period=='MEDIUM' else pd.DateOffset(years=1,days=10))
                disposal=days[days>=bound][0]
                for day in days[(days>event['record_date']) & (days<=disposal)]:
                    ledger.on_open(day)
                    if day==disposal:ledger.sell(event['symbol'],1000,10)
                    ledger.on_close();ledger.simulate_tax_debit()
                self.assertEqual(ledger.cash,expected);self.assertEqual(ledger.tax_reserve(),0)

    def test_exact_approval_payload_and_all_earlier_events_preserved(self):
        event=new_events()[0];days=pd.bdate_range('2013-05-10',periods=30)
        self.assertEqual(audited_events()[:-1],prior_events());self.assertEqual(len(audited_events()),11)
        for field,value in [('bonus_per_share','.1'),('cash_per_share','.3'),('full_PIT_certified',True),
                            ('credit_date',event['ex_date'])]:
            bad=deepcopy(event);bad[field]=value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'audited'):DerivedRightsLedger(200000,days,[bad])
        with self.assertRaisesRegex(ValueError,'share-credit'):DerivedRightsLedger(200000,days,[],[event])
        with self.assertRaisesRegex(ValueError,'Duplicate'):DerivedRightsLedger(200000,days,[event,event])
        with self.assertRaisesRegex(ValueError,'calendar'):
            DerivedRightsLedger(200000,days[days!=event['ex_date']],[event])

    def test_wrappers_restore_frozen_bindings_on_execution_error(self):
        original=physical.previous.SimulationLedger
        def fail_init(*args,**kwargs):
            self.assertIs(physical.previous.SimulationLedger,DerivedRightsLedger)
            raise ValueError('fixture init failure')
        with patch.object(physical.previous.PhysicalReplay,'__init__',side_effect=fail_init):
            with self.assertRaisesRegex(ValueError,'fixture'):physical.PhysicalReplay()
        self.assertIs(physical.previous.SimulationLedger,original)
        original=sleeve.previous.PhysicalReplay
        def fail_execute(*args,**kwargs):
            self.assertIs(sleeve.previous.PhysicalReplay,physical.PhysicalReplay)
            raise ValueError('fixture execution failure')
        with patch.object(sleeve.previous,'execute',side_effect=fail_execute):
            with self.assertRaisesRegex(ValueError,'fixture'):sleeve.execute()
        self.assertIs(sleeve.previous.PhysicalReplay,original)


if __name__=='__main__':unittest.main(verbosity=2)
