from copy import deepcopy
import unittest

from asr_exact_no_sale_v107 import batch_classify


class ExactSellTests(unittest.TestCase):
    def setUp(self):
        self.facts = [dict(fact_id='test_open', symbol='sz002573', exact_opening_date='2013-12-23')]
        self.detail = dict(result=dict(state='UNRESOLVED', net_return=None, net_pnl_cny=None,
            sleeve_positive=None, reasons=['EXECUTION_INPUT_UNRESOLVED'], end_cash_cny='200000.00',
            end_physical_shares=0, first_interruption=None, unknown_execution_inputs=[
                dict(symbol='sz002573', date='2013-12-23', reason='MISSING_CURRENT_BAR')]),
            orders=[dict(symbol='sz002573', date='2013-12-23', side='sell', filled_qty=0,
                status='BLOCKED', reason='MISSING_CURRENT_BAR', batch_id='original', price=None,
                notional=None, fees=None, cash_after=None)],
            batches=[dict(symbol='sz002573', net_pnl_cny='0.00')], claims=[], equity=[dict(state='KNOWN_DIAGNOSTIC')])

    def test_exact_open_explains_only_original_no_fill_without_mutation(self):
        before = deepcopy(self.detail)
        result, proofs = batch_classify(self.detail, self.facts)
        self.assertEqual(len(proofs), 1)
        self.assertEqual(result['net_return'], 0)
        self.assertEqual(self.detail, before)

    def test_opening_fact_does_not_explain_missing_previous_session(self):
        self.detail['result']['unknown_execution_inputs'].append(dict(symbol='sz002573', date='2013-12-24', reason='MISSING_PREVIOUS_SESSION'))
        result, proofs = batch_classify(self.detail, self.facts)
        self.assertEqual(len(proofs), 1)
        self.assertIsNone(result['net_return'])

    def test_filled_financially_populated_or_buy_order_is_not_excused(self):
        for field, value in [('filled_qty', 100), ('price', '1.00'), ('side', 'buy')]:
            changed = deepcopy(self.detail)
            changed['orders'][0][field] = value
            result, proofs = batch_classify(changed, self.facts)
            self.assertEqual(proofs, [])
            self.assertIsNone(result['net_return'])

    def test_other_day_or_equity_unknown_keeps_result_unknown(self):
        changed = deepcopy(self.detail)
        changed['result']['unknown_execution_inputs'][0]['date'] = '2013-12-24'
        self.assertEqual(batch_classify(changed, self.facts)[1], [])
        self.detail['equity'][0]['state'] = 'UNKNOWN'
        self.assertIsNone(batch_classify(self.detail, self.facts)[0]['net_return'])

    def test_sparse_immature_record_is_unchanged(self):
        sparse = dict(result=dict(state='IMMATURE_H5_AT_FROZEN_END'))
        self.assertEqual(batch_classify(sparse, self.facts), (sparse['result'], []))


if __name__ == '__main__':
    unittest.main()
