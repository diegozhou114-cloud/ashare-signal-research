"""开盘执行与候选筛选不能依赖事后收盘价或未来标签是否存在。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
import unittest
from unittest.mock import Mock, patch
import numpy as np
import pandas as pd
from execution_v3 import simulate
import model_pipeline_v3 as pipeline


class Tests(unittest.TestCase):
    def scenario(self):
        dates = pd.bdate_range('2024-01-02', periods=5)
        bars = {symbol: pd.DataFrame({'date': dates, 'open': 10., 'close': 10.,
                                     'raw_open': 10., 'raw_close': 10.,
                                     'adjust_factor': 1., 'amount': 1e8})
                for symbol in ['sh600000', 'sh600004']}
        pred = pd.DataFrame([{'date': date, 'symbol': symbol, 'score': score}
                             for date in dates[:3]
                             for symbol, score in [('sh600000', 2.), ('sh600004', 1.)]])
        cfg = {'initial_cash': 1e6, 'rebalance_every': 1, 'top_k': 2,
               'gross_exposure': .5, 'max_position_weight': .5, 'slippage_bps': 0.,
               'commission_rate': 0., 'min_commission': 0., 'transfer_rate': 0.}
        return dates, bars, pred, cfg

    def test_same_session_close_cannot_change_opening_requests_or_fills(self):
        dates, bars, pred, cfg = self.scenario()
        _, _, original = simulate(pred, bars, dates, config=cfg)
        columns = ['portfolio', 'date', 'symbol', 'side', 'requested_qty', 'filled_qty', 'notional']
        expected = original.loc[original.date <= dates[2], columns].reset_index(drop=True)
        for close in [9.6, 10.4]:
            changed = {symbol: frame.copy() for symbol, frame in bars.items()}
            changed['sh600000'].loc[2, ['close', 'raw_close']] = close
            _, _, orders = simulate(pred, changed, dates, config=cfg)
            actual = orders.loc[orders.date <= dates[2], columns].reset_index(drop=True)
            pd.testing.assert_frame_equal(expected, actual)

    def test_close_is_still_used_for_end_of_day_equity_on_non_rebalance_day(self):
        dates, bars, pred, cfg = self.scenario()
        bars['sh600000'].loc[2, ['close', 'raw_close']] = 10.4
        _, equity, _ = simulate(pred[pred.date == dates[0]], bars, dates, config=cfg)
        self.assertAlmostEqual(equity.loc[equity.date == dates[2], 'nav_strategy'].iloc[0], 1.01)

    def test_missing_session_open_carries_previous_close_for_sizing(self):
        dates, bars, pred, cfg = self.scenario()
        # 次日停牌时估值保留上一收盘，不能改用更早的开盘价。
        bars['sh600000'].loc[1, ['close', 'raw_close']] = 10.4
        bars['sh600000'] = bars['sh600000'].drop(index=2)
        changed = {symbol: frame.copy() for symbol, frame in bars.items()}
        changed['sh600000'].loc[1, ['open', 'raw_open']] = 9.8
        # 只直接检查估值边界，避免前一日不同成交价本来就应改变持仓数量。
        from execution_v3 import _Account, _Position, _prepare, _config, _mark_account
        account = _Account(_config(cfg))
        account.cash = 900000.
        account.positions['sh600000'] = _Position(1., 10.4, {dates[1]: 10000.})
        value = _mark_account(account, _prepare(changed, ['sh600000']), dates[2], dates[1], side='open')
        self.assertEqual(value, 1004000.)

    def test_walk_predictions_do_not_filter_by_future_label_availability(self):
        dates = pd.bdate_range('2020-01-02', periods=620)
        panel = pd.DataFrame({'date': dates, 'symbol': 'sh600000', 'feature': 1.,
                              'liq_ok': True, 'target': .1,
                              'label_end': pd.Series(dates).shift(-6)})
        panel.loc[605, 'target'] = np.nan
        panel.loc[614:, 'target'] = np.nan
        predictor = Mock()
        predictor.predict.side_effect = lambda values: np.zeros(len(values))
        with patch.object(pipeline, 'fit', return_value=(predictor, 500)):
            pred, folds = pipeline.walk(panel, ['feature'], {'seed': 1})
        self.assertEqual(pred.date.tolist(), dates[600:].tolist())
        self.assertIn(dates[605], set(pred.date))
        self.assertTrue(pd.isna(pred.loc[pred.date == dates[605], 'target'].iloc[0]))
        self.assertLess(pd.Timestamp(folds[0]['last_train_label_end']), dates[600])


if __name__ == '__main__':
    unittest.main(verbosity=2)
