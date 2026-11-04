"""证券代码、历史名称和快照完整性边界测试；不需要联网。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import pandas as pd
import akshare_source as source
import reference_audit as audit


def tables():
    return {
        'sh_listed': pd.DataFrame({'证券代码': ['600000'], '证券简称': ['浦发银行'], '上市日期': ['1999-11-10']}),
        'sz_listed': pd.DataFrame({'A股代码': ['000001', '300001'], 'A股简称': ['平安银行', '某某'],
                                    'A股上市日期': ['1991-04-03', '2010-01-01'], '板块': ['主板', '创业板']}),
        'sh_delisted_raw': pd.DataFrame({'A_STOCK_CODE': ['600190', '600190'],
                                         'COMPANY_CODE': ['600190', '600190'],
                                         'COMPANY_ABBR': ['退市锦港', '退市锦港'],
                                         'STOCK_TYPE': ['1', '2'], 'LIST_BOARD': ['1', '1'],
                                         'LIST_DATE': ['19990609', '19980519'],
                                         'DELIST_DATE': ['20250728', '20250728']}),
        'sz_delisted': pd.DataFrame({'证券代码': ['000004', '200001'], '证券简称': ['国华退', '某B'],
                                     '上市日期': ['1990-12-01', '1992-01-01'],
                                     '终止上市日期': ['2026-07-14', '2000-01-01']}),
        'sz_name_changes': pd.DataFrame({'证券代码': ['000004', '000004'],
                                         '变更日期': ['2022-05-06', '2023-06-28'],
                                         '变更前简称': ['国华网安', 'ST国华'],
                                         '变更后简称': ['ST 国华', '国华网安']}),
    }


class Tests(unittest.TestCase):
    def setUp(self):
        self.frames = tables()
        self.master = audit.security_master(self.frames, '2026-11-04T10:00:00+08:00')
        self.events = audit.audited_name_events(self.frames['sz_name_changes'])

    def row(self, date, symbol='sz000004', events=None):
        daily = audit.daily_evidence(self.master, self.events if events is None else events, date)
        return daily[daily.symbol.eq(symbol)].iloc[0]

    def test_sse_keeps_a_security_date_and_excludes_b_row(self):
        row = self.master[self.master.symbol.eq('sh600190')]
        self.assertEqual(len(row), 1)
        self.assertEqual(row.listing_date.iloc[0], pd.Timestamp('1999-06-09'))
        self.assertEqual(set(self.master.symbol), {'sh600000', 'sh600190', 'sz000001', 'sz000004'})

    def test_current_exit_name_does_not_remove_historical_security_or_backfill_st(self):
        row = self.row('2021-01-04')
        self.assertEqual(row.listing_evidence, 'within_reported_interval')
        self.assertEqual(row.name_evidence, 'unknown')
        self.assertTrue(pd.isna(row.observed_name))
        self.assertFalse(row.backtest_eligible)
        self.assertNotIn('provider_name', row.index)

    def test_effective_day_boundary_and_no_future_backfill(self):
        self.assertEqual(self.row('2022-05-05').name_evidence, 'unknown')
        self.assertEqual(self.row('2022-05-06').name_evidence, 'risk_warning_name')
        self.assertEqual(self.row('2023-06-27').name_evidence, 'risk_warning_name')
        row = self.row('2023-06-28')
        self.assertEqual(row.name_evidence, 'normal_name')
        self.assertFalse(row.backtest_eligible)
        self.assertFalse(row.publication_time_verified)

    def test_reported_listing_and_delisting_days_are_not_last_trade_assumptions(self):
        self.assertEqual(self.row('1990-11-30').listing_evidence, 'before_reported_listing')
        self.assertEqual(self.row('1990-12-01').listing_evidence, 'within_reported_interval')
        self.assertEqual(self.row('2026-07-14').listing_evidence, 'on_or_after_reported_delisting')

    def test_ambiguous_identity_is_preserved_and_blocked(self):
        self.frames['sz_listed'].loc[2] = ['000004', '国华网安', '1990-12-01', '主板']
        master = audit.security_master(self.frames, '2026-11-04T10:00:00+08:00')
        rows = audit.daily_evidence(master, self.events, '2024-01-02').query("symbol == 'sz000004'")
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows.listing_evidence.eq('ambiguous_identity').all())
        self.assertFalse(rows.backtest_eligible.any())

    def test_name_only_historical_code_is_preserved_as_unknown_identity(self):
        self.frames['sz_name_changes'].loc[2] = ['000022', '2018-12-26', '深赤湾A', '招商港口']
        master = audit.security_master(self.frames, '2026-11-04T10:00:00+08:00')
        events = audit.audited_name_events(self.frames['sz_name_changes'])
        row = audit.daily_evidence(master, events, '2021-01-04').query("symbol == 'sz000022'").iloc[0]
        self.assertEqual(row.source_table, 'sz_name_changes_only')
        self.assertEqual(row.listing_evidence, 'ambiguous_identity')
        self.assertFalse(row.backtest_eligible)

    def test_bad_identity_dates_do_not_qualify(self):
        self.frames['sh_listed'].loc[0, '上市日期'] = 'unknown'
        master = audit.security_master(self.frames, '2026-11-04T10:00:00+08:00')
        row = audit.daily_evidence(master, self.events, '2024-01-02').query("symbol == 'sh600000'").iloc[0]
        self.assertEqual(row.listing_evidence, 'ambiguous_identity')

    def test_name_gap_marks_uncertainty_only_after_observed_event(self):
        self.frames['sz_name_changes'].loc[1, '变更前简称'] = '*ST另一名'
        events = audit.audited_name_events(self.frames['sz_name_changes'])
        self.assertEqual(self.row('2022-05-06', events=events).name_evidence, 'risk_warning_name')
        self.assertEqual(self.row('2023-06-28', events=events).name_evidence, 'uncertain_name_chain')

    def test_same_day_conflicting_names_never_select_a_normal_state(self):
        self.frames['sz_name_changes'].loc[1, '变更日期'] = '2022-05-06'
        events = audit.audited_name_events(self.frames['sz_name_changes'])
        self.assertEqual(self.row('2022-05-06', events=events).name_evidence, 'uncertain_name_chain')

    def test_full_width_and_spaces_are_not_false_chain_gaps(self):
        self.frames['sz_name_changes'].loc[0, '变更后简称'] = 'ＳＴ 国 华'
        events = audit.audited_name_events(self.frames['sz_name_changes'])
        self.assertFalse(events.name_chain_issue.ne('').any())
        self.assertEqual(events.after_name_state.iloc[0], 'risk_warning_name')

    def test_future_audit_date_rejected(self):
        with self.assertRaises(ValueError):
            self.row('2026-11-05')

    def test_sse_partial_page_fails_and_query_metadata_preserved(self):
        frame = self.frames['sh_delisted_raw'].iloc[:1]
        response = Mock()
        for total, succeeds in [(2, False), (1, True)]:
            response.json.return_value = {'result': frame.to_dict('records'), 'pageHelp': {'total': total}}
            with patch.object(source.requests, 'get', return_value=response):
                if succeeds:
                    result = source.sh_delisted_raw()
                    self.assertEqual(result.attrs['source_query']['params']['STOCK_TYPE'], '1')
                else:
                    with self.assertRaises(ValueError):
                        source.sh_delisted_raw()

    def test_input_hashes_and_success_required_and_run_never_changes_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snapshot = root / 'input'
            snapshot.mkdir()
            manifest = {'run_id': 'test', 'retrieved_at': '2026-11-04T10:00:00+08:00', 'tasks': {}}
            for name, frame in self.frames.items():
                data = frame.to_csv(index=False).encode()
                (snapshot / f'{name}.csv').write_bytes(data)
                manifest['tasks'][name] = {'ok': True, 'file': f'{name}.csv', 'rows': len(frame),
                                           'sha256': hashlib.sha256(data).hexdigest()}
            (snapshot / 'manifest.json').write_text(json.dumps(manifest))
            with patch.object(audit, 'ROOT', root):
                result = audit.run(snapshot, ['2022-05-06'])
            self.assertEqual(result['daily']['2022-05-06']['backtest_eligible'], 0)
            self.assertFalse(result['model_changed'])
            self.assertFalse(result['historical_universe_complete'])
            self.assertFalse((root / 'models_v3').exists())
            (snapshot / 'sz_listed.csv').write_text('corrupted')
            with self.assertRaisesRegex(ValueError, '指纹'):
                audit.read_snapshot(snapshot)
            manifest['tasks']['sh_listed']['ok'] = False
            (snapshot / 'manifest.json').write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, '未成功'):
                audit.read_snapshot(snapshot)


if __name__ == '__main__':
    unittest.main(verbosity=2)
