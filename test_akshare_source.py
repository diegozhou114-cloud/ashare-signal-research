"""离线检查单位、截止日、来源回退与历史状态边界。"""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pandas as pd
import akshare_source as ak
import akshare_ingest as ingest
import source_router_v3 as router


def em_frame(date='2024-01-02', volume=123):
    return pd.DataFrame({'日期': [date], '开盘': [10.], '收盘': [10.5],
                         '最高': [11.], '最低': [9.], '成交量': [volume], '成交额': [125000.]})


def slow_query():
    time.sleep(10)


class Tests(unittest.TestCase):
    def test_em_is_raw_and_normalizes_lots_once(self):
        from unittest.mock import Mock
        api = SimpleNamespace(stock_zh_a_hist=Mock(return_value=em_frame()))
        with patch.object(ak, 'client', return_value=api):
            bars = ak.history('sh600000', '2024-01-01', '2024-01-03')
        self.assertEqual(bars.volume.iloc[0], 12300)
        self.assertEqual(bars.amount_actual.iloc[0], 125000)
        self.assertEqual(api.stock_zh_a_hist.call_args.kwargs['adjust'], '')
        self.assertEqual(bars.source.iloc[0], 'akshare_eastmoney_raw')

    def test_index_dispatches_to_tencent_without_reinterpreting_as_stock(self):
        from unittest.mock import Mock
        frame = pd.DataFrame({'date': ['2024-01-02'], 'open': [10.], 'close': [10.5],
                              'high': [11.], 'low': [9.], 'volume': [12300.], 'amount': [125000.]})
        api = SimpleNamespace(stock_zh_a_hist_tx=Mock(return_value=frame))
        with patch.object(ak, 'client', return_value=api):
            bars = ak.history('sh000300', '2024-01-01', '2024-01-02')
        self.assertEqual(bars.volume.iloc[0], 12300)
        self.assertEqual(api.stock_zh_a_hist_tx.call_args.kwargs['symbol'], 'sh000300')
        self.assertEqual(api.stock_zh_a_hist_tx.call_args.kwargs['adjust'], '')

    def test_historical_stale_allowed_but_refresh_stale_rejected(self):
        api = SimpleNamespace(stock_zh_a_hist=lambda **kwargs: em_frame())
        with patch.object(ak, 'client', return_value=api):
            self.assertEqual(len(ak.history('sh600200', '2024-01-01', '2024-01-03')), 1)
            with self.assertRaises(ValueError):
                router.akshare('sh600200', 35, '2024-01-03')

    def test_future_and_out_of_range_rows_are_not_returned(self):
        frame = pd.concat([em_frame('2023-12-29'), em_frame(), em_frame('2024-01-03')])
        api = SimpleNamespace(stock_zh_a_hist=lambda **kwargs: frame)
        with patch.object(ak, 'client', return_value=api):
            bars = ak.history('sh600000', '2024-01-01', '2024-01-02')
        self.assertEqual(bars.day.tolist(), [pd.Timestamp('2024-01-02')])

    def test_invalid_amount_and_duplicate_dates_are_rejected(self):
        for frame in [em_frame().assign(成交额=float('inf')), pd.concat([em_frame(), em_frame()])]:
            with patch.object(ak, 'client', return_value=SimpleNamespace(stock_zh_a_hist=lambda **k: frame)):
                with self.assertRaises(ValueError):
                    ak.history('sh600000', '2024-01-01', '2024-01-02')

    def test_excluded_boards_and_bad_range_do_not_query(self):
        with patch.object(ak, 'client') as client:
            for symbol in ['sz300001', 'sh688001', 'bj920001', 'sh900901', '../bad']:
                with self.assertRaises(ValueError):
                    ak.history(symbol, '2024-01-01', '2024-01-02')
            with self.assertRaises(ValueError):
                ak.history('sh600000', '2024-01-03', '2024-01-02')
        client.assert_not_called()

    def test_akshare_fallback_receipt_keeps_underlying_source(self):
        bars = router.normalize([{'day': '2024-01-02', 'open': 10, 'high': 11,
                                  'low': 9, 'close': 10.5, 'volume': 12300}],
                                'akshare_eastmoney_raw', '2024-01-02')
        def failed(*args):
            raise ValueError('unavailable')
        with patch.dict(router.PROVIDERS, {'test_failure': failed, 'akshare': lambda *a: bars}):
            _, attempts = router.fetch_raw('sh600000', '2024-01-02', order=['test_failure', 'akshare'])
        self.assertFalse(attempts[0]['ok'])
        self.assertEqual(attempts[-1]['source'], 'akshare_eastmoney_raw')

    def test_st_name_events_are_evidence_not_complete_eligibility(self):
        frame = pd.DataFrame({'证券代码': ['000004', '000004', '300001'],
                              '变更日期': ['2022-05-06', '2023-06-28', '2023-01-01'],
                              '变更前简称': ['国华网安', 'ST国华', '某某'],
                              '变更后简称': ['ST 国 华', '国华网安', '*ST某某']})
        events = ak.name_events(frame)
        self.assertEqual(events.after_name_state.tolist(), ['risk_warning_name', 'normal_name'])
        self.assertFalse(events.history_complete.any())
        self.assertEqual(ak.name_state('G*ST国农'), 'risk_warning_name')
        self.assertEqual(ak.name_state('SST某某'), 'risk_warning_name')
        self.assertEqual(ak.name_state(None), 'unknown')
        self.assertEqual(ak.name_state('国华退'), 'exit_name')

    def test_refresh_assembles_akshare_raw_and_preserves_provenance(self):
        import data_refresh_v31 as refresh
        from data_v3 import assemble
        rows = [dict(day=d, open=10., high=11., low=9., close=10.5, volume=12300.)
                for d in ['2024-01-01', '2024-01-02']]
        factors = [{'d': '1900-01-01', 'f': 1}]
        old = assemble(rows[:1], factors, '2024-01-01')
        raw = router.normalize(rows, 'akshare_eastmoney_raw', '2024-01-02')
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / 'bars').mkdir()
            (data / 'receipts').mkdir()
            old.to_csv(data / 'bars/sh600000.csv', index=False)
            with patch.object(refresh, 'D', data), \
                    patch.object(refresh, 'fetch_raw', return_value=(raw, [{'provider': 'akshare'}])), \
                    patch.object(refresh, 'fetch_factors', return_value=factors):
                bars, receipt = refresh.update_one('sh600000', pd.Timestamp('2024-01-02'), data / 'receipts')
        self.assertEqual(bars.volume_shares.iloc[-1], 12300)
        self.assertEqual(bars.raw_close.iloc[-1], 10.5)
        self.assertEqual(bars.data_source.iloc[-1], 'akshare_eastmoney_raw_x_sina_hfq_factor')
        self.assertEqual(receipt['source'], 'akshare_eastmoney_raw')
        self.assertEqual(receipt['overlap_checked'], 1)

    def test_future_suspensions_filtered_and_unknown_end_not_asserted_active(self):
        frame = pd.DataFrame({'代码': ['a', 'b', 'c', 'd'], '名称': ['甲', '乙', '丙', '丁'],
                              '停牌时间': ['2024-04-23', '2026-11-03', '2024-01-01', '2024-04-22'],
                              '停牌截止时间': ['2024-04-29', None, '2024-01-03', None],
                              '预计复牌时间': ['2024-04-30', '2026-11-04', '2024-01-04', None]})
        selected = ak.suspensions_on(frame, '2024-04-26')
        self.assertEqual(selected['代码'].tolist(), ['a', 'd'])
        self.assertEqual(selected.suspension_state.tolist(), ['observed_interval', 'unknown_end'])
        self.assertNotIn('预计复牌时间', selected)

    def test_announcement_application_never_becomes_verified_event(self):
        frame = pd.DataFrame({'公告时间': ['2024-03-20', '2025-01-01'],
                              '公告标题': ['申请<em>撤销</em>退市风险警示并继续其他风险警示', '未来公告'],
                              '公告链接': ['https://example.org/a', 'https://example.org/b'],
                              '简称': ['*ST某某', '未来名称']})
        api = SimpleNamespace(stock_zh_a_disclosure_report_cninfo=lambda **k: frame)
        with patch.object(ak, 'client', return_value=api):
            rows = ak.announcements('sh600117', '2024-01-01', '2024-12-31')
        self.assertEqual(len(rows), 1)
        self.assertIn('申请撤销', rows.title.iloc[0])
        self.assertFalse(rows.event_verified.any())
        self.assertTrue(rows.effective_date.isna().all())

    def test_wall_timeout_terminates_query(self):
        with self.assertRaises(TimeoutError):
            ingest.bounded_query(slow_query, timeout=.1)

    def test_failed_collection_is_audited_and_no_model_or_ranking_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'reports_v3').mkdir()
            ranking = root / 'reports_v3/latest_ranking.csv'
            ranking.write_text('old ranking')
            with patch.object(ingest, 'ROOT', root), patch.object(ingest, 'latest_completed_day', return_value=pd.Timestamp('2024-01-03')), \
                    patch.object(ak, 'client', return_value=SimpleNamespace(__version__='test')), \
                    patch.object(ingest, 'bounded_query', side_effect=TimeoutError('source timeout')):
                result = ingest.run(['sh600000'], '2024-01-01', '2024-01-05', output=root / 'data')
            self.assertEqual(result['status'], 'PARTIAL_RESEARCH_ONLY')
            self.assertEqual(result['effective_end'], '2024-01-03')
            self.assertFalse(result['historical_st_complete'])
            self.assertFalse(result['model_changed'])
            self.assertEqual(ranking.read_text(), 'old ranking')
            self.assertTrue((root / 'reports_v3/akshare_connection.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
