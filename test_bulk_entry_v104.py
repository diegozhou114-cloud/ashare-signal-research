from copy import deepcopy
import unittest

from asr_bulk_entry_v104 import batch_classify


class BulkEntryTests(unittest.TestCase):
    def setUp(self):
        self.facts = [dict(fact_id='test_' + s, symbol=s, exact_opening_date='2017-04-13')
                      for s in ['sh600000', 'sz000856']]
        self.detail = dict(result=dict(state='UNRESOLVED', net_return=None, net_pnl_cny=None,
            sleeve_positive=None, reasons=['EXECUTION_INPUT_UNRESOLVED'], end_cash_cny='200000.00',
            end_physical_shares=0, first_interruption=None, unknown_execution_inputs=[
                dict(symbol=f['symbol'], date='2017-04-13', reason='ENTRY_BAR_MISSING') for f in self.facts]),
            orders=[dict(symbol=f['symbol'], date='2017-04-13', side='buy', filled_qty=0,
                status='BLOCKED', reason='MISSING_CURRENT_BAR', batch_id=None, price=None,
                notional=None, fees=None, cash_after=None) for f in self.facts],
            candidates=[dict(symbol=f['symbol'], entry_date='2017-04-13', status='MISSING_CURRENT_BAR', batch_id=None)
                        for f in self.facts], batches=[], claims=[], equity=[dict(state='KNOWN_DIAGNOSTIC')])

    def test_two_facts_must_both_resolve_before_cash_return_is_exposed(self):
        old = deepcopy(self.detail)
        result, proofs = batch_classify(self.detail, self.facts)
        self.assertEqual(len(proofs), 2)
        self.assertEqual(result['net_return'], 0)
        self.assertEqual(self.detail, old)
        self.assertIsNone(batch_classify(self.detail, self.facts[:1])[0]['net_return'])

    def test_populated_financial_field_keeps_other_rejection_unknown(self):
        self.detail['orders'][1]['price'] = '1.00'
        result, proofs = batch_classify(self.detail, self.facts)
        self.assertEqual(len(proofs), 1)
        self.assertIsNone(result['net_return'])

    def test_immature_case_is_unchanged(self):
        self.detail['result']['state'] = 'IMMATURE_H5_AT_FROZEN_END'
        self.assertEqual(batch_classify(self.detail, self.facts), (self.detail['result'], []))


if __name__ == '__main__':
    unittest.main()
