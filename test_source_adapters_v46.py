"""Real source coefficients, approval linkage and fractional refusal boundaries."""
from copy import deepcopy
from decimal import Decimal as D
import json
import unittest

import pandas as pd

from mixed_settlement_v37 import validate_mixed
from run_asr_physical_v46 import PUB, new_events
from transfer_settlement_v45 import TransferSimulationLedger, validate_transfer


class SourceAdapterCases(unittest.TestCase):
    def events(self):
        return new_events(json.loads((PUB/'source_review.json').read_text()))

    def test_source_coefficients_match_independent_transcription(self):
        events = self.events()
        expected = [(0,'.1798148','0','.9989711','.1708241','.0269721','.0089907'),
                    (2,'.04','0','0','.038','.006','.002'),
                    (16,'.08','.25','.15','.0635','.0495','.0165')]
        keys = ['cash_per_share','bonus_per_share','transfer_per_share','announced_net_cash_per_share',
                'announced_short_supplement_per_old_share','announced_medium_supplement_per_old_share']
        self.assertEqual([e['source_index'] for e in events], [r[0] for r in expected])
        for e,row in zip(events,expected):
            self.assertEqual([D(e[k]) for k in keys], [D(v) for v in row[1:]])
        self.assertEqual(validate_transfer(events[0])['transfer_per_share'], '0.9989711')
        self.assertTrue(validate_mixed(events[2])['literal_mixed_coefficients'])
        # Issuer rounding is retained, not normalized to unrounded tax arithmetic.
        self.assertNotEqual(D(events[0]['cash_per_share'])*D('.95'), D(events[0]['announced_net_cash_per_share']))

    def test_real_fractional_allocation_refuses_without_mutating_account(self):
        event = self.events()[0]
        sessions = pd.bdate_range('2013-05-20','2013-05-28')
        ledger = TransferSimulationLedger(200000, sessions, [], [event])
        for i,day in enumerate(sessions):
            ledger.on_open(day)
            if i == 0:
                ledger.buy(event['symbol'],700,9)
            keys = ['cash','physical_lots','tax_lots','claims','receipts','tax_disposals','closed']
            before = deepcopy([getattr(ledger,k) for k in keys])
            guard = ledger.scope_guard(day, 'RECORD_CLOSE')
            if day == pd.Timestamp(event['record_date']):
                self.assertEqual(guard, dict(reason='MIXED_FRACTIONAL_ALLOCATION_UNKNOWN',symbol=event['symbol']))
                self.assertEqual([getattr(ledger,k) for k in keys], before)
                self.assertEqual(ledger.claims, [])
                return
            self.assertIsNone(guard)
            ledger.on_close()
        self.fail('Registered fractional guard was not reached')

    def test_missing_chain_or_mixed_clock_still_refuses(self):
        transfer,_,mixed = self.events()
        del transfer['zero_bonus_certification']
        with self.assertRaises(ValueError):
            validate_transfer(transfer)
        mixed['credit_date'] = None
        with self.assertRaises(ValueError):
            validate_mixed(mixed)
        self.assertEqual({e['source_index'] for e in self.events()}, {0,2,16})


if __name__ == '__main__':
    unittest.main(verbosity=2)
