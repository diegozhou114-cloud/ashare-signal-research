from copy import deepcopy
import json
from pathlib import Path
import unittest

from asr_entry_pause_v101 import classify, validate_binding


class RejectedBuyEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.binding = json.loads(Path('research/asr_v101_entry_binding.json').read_text())
        self.fact = validate_binding(self.binding)
        self.detail = dict(result=dict(state='UNRESOLVED', net_return=None, net_pnl_cny=None,
            sleeve_positive=None, reasons=['EXECUTION_INPUT_UNRESOLVED'], end_cash_cny='200000.00',
            end_physical_shares=0, first_interruption=None, unknown_execution_inputs=[
                dict(symbol='sz000661', date='2013-05-20', reason='ENTRY_BAR_MISSING'),
                dict(symbol='sz000661', date='2013-05-20', reason='MISSING_CURRENT_BAR')]),
            orders=[dict(symbol='sz000661', date='2013-05-20', side='buy', filled_qty=0,
                status='BLOCKED', reason='MISSING_CURRENT_BAR', batch_id=None, price=None,
                notional=None, fees=None, cash_after=None)],
            candidates=[dict(symbol='sz000661', entry_date='2013-05-20', status='MISSING_CURRENT_BAR', batch_id=None)],
            batches=[], claims=[], equity=[dict(state='KNOWN_DIAGNOSTIC')])

    def test_exact_open_state_explains_rejection_without_mutating_economics(self):
        original = deepcopy(self.detail)
        result, proofs = classify(self.detail, self.fact)
        self.assertEqual(len(proofs), 2)
        self.assertEqual(result['net_return'], 0)
        self.assertEqual(self.detail, original)

    def test_no_extension_to_other_days_or_symbols(self):
        for field, value in [('date', '2013-05-21'), ('symbol', 'sh600418')]:
            d = deepcopy(self.detail)
            for row in d['result']['unknown_execution_inputs']:
                row[field] = value
            self.assertEqual(classify(d, self.fact)[1], [])
            self.assertIsNone(classify(d, self.fact)[0]['net_return'])

    def test_filled_or_financially_populated_buy_is_never_excused(self):
        for field, value in [('filled_qty', 100), ('price', '1.00'), ('cash_after', '200000'), ('side', 'sell')]:
            d = deepcopy(self.detail)
            d['orders'][0][field] = value
            self.assertEqual(classify(d, self.fact)[1], [])
            self.assertIsNone(classify(d, self.fact)[0]['net_return'])

    def test_other_unknown_or_unsettled_state_keeps_net_metrics_null(self):
        for kind in ('source', 'equity'):
            d = deepcopy(self.detail)
            if kind == 'source':
                d['result']['unknown_execution_inputs'].append(dict(symbol='sh600418', date='2013-05-20', reason='ENTRY_BAR_MISSING'))
            else:
                d['equity'][0]['state'] = 'UNKNOWN'
            self.assertIsNone(classify(d, self.fact)[0]['net_return'])

    def test_date_pit_and_literal_quote_mutations_are_rejected(self):
        for key, value in [('opening_date', '2013-05-19'), ('original_signal_pit_available', True)]:
            b = deepcopy(self.binding)
            b[key] = value
            with self.assertRaises(AssertionError):
                validate_binding(b)
        b = deepcopy(self.binding)
        b['proof']['quote'] = '预计自2013年5月20日停牌'
        with self.assertRaises(AssertionError):
            validate_binding(b)


if __name__ == '__main__':
    unittest.main()
