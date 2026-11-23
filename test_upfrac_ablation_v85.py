"""Checks for leakage, population and surgical feature-selection boundaries."""
import hashlib
import unittest

import pandas as pd

from asr_upfrac_ablation_v85 import REMOVED, ablation_columns, validate_training
from feature_engine import make_features


class AblationTests(unittest.TestCase):
    def test_removes_only_declared_five_columns_in_original_order(self):
        prices = pd.DataFrame({c: [1.0] * 130 for c in ['open', 'high', 'low', 'close', 'volume']})
        columns = list(make_features(prices))
        result = ablation_columns(columns)
        self.assertEqual(len(result), 61)
        self.assertEqual([c for c in columns if c not in result], REMOVED)
        self.assertEqual(result, [c for c in columns if not c.startswith('upfrac_')])

    def test_schema_drift_fails(self):
        columns = ['feature_' + str(i) for i in range(61)] + REMOVED
        for altered in [columns[:-1], columns + ['extra'], columns[:-1] + [columns[0]],
                        ['upfrac_999'] + columns[1:]]:
            with self.assertRaises(ValueError):
                ablation_columns(altered)

    def training(self):
        panel = pd.DataFrame(dict(date=pd.to_datetime(['2020-01-02', '2020-01-03']),
            symbol=['sh600000', 'sh600000'], entry_date=pd.to_datetime(['2020-01-03', '2020-01-06']),
            label_end=pd.to_datetime(['2020-01-06', '2020-01-07']), liq_ok=[True, True], target=[0.1, -0.1]))
        spec = dict(expected_training=dict(rows=2, dates=2, window=dict(train_start='2020-01-02',
            train_end='2020-01-03', last_train_label='2020-01-07'),
            identity_sha256=hashlib.sha256(panel[['date', 'symbol']].to_csv(index=False).encode()).hexdigest()))
        return panel, spec

    def test_original_training_boundary_accepts(self):
        panel, spec = self.training()
        self.assertEqual(validate_training(panel, spec), spec['expected_training']['window'])

    def test_future_labels_and_noncausal_entries_rejected(self):
        panel, spec = self.training()
        for column, value in [('label_end', pd.Timestamp('2021-01-01')),
                              ('entry_date', pd.Timestamp('2020-01-01')),
                              ('label_end', pd.NaT), ('target', float('inf')), ('liq_ok', False)]:
            altered = panel.copy()
            altered.loc[0, column] = value
            with self.assertRaises(ValueError):
                validate_training(altered, spec)

    def test_identity_or_row_population_change_rejected(self):
        panel, spec = self.training()
        for altered in [panel.iloc[:1], panel.iloc[::-1].reset_index(drop=True),
                        panel.assign(symbol=['sh600001', 'sh600001'])]:
            with self.assertRaises(ValueError):
                validate_training(altered, spec)


if __name__ == '__main__':
    unittest.main()
