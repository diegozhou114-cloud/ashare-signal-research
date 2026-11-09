"""Independently check persisted v11 selections, rule definitions and receipts.

Uses the immutable v8 feature cache, not v11 feature/scoring/risk functions.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from audit_research_run import audit


def run():
    base = ROOT/'data_research/asr_v8'
    out, pub = ROOT/'data_research/asr_v11', ROOT/'reports_v3/asr_v11'
    spec = json.loads((ROOT/'research/asr_v11_validation.json').read_text())
    summary = json.loads((pub/'summary.json').read_text())
    assert sha(ROOT/'research/asr_v11_validation.json') == summary['spec_sha256']
    for path, expected in spec['inputs_sha256'].items():
        assert sha(ROOT/path) == expected, path
    for path, expected in summary['source_sha256'].items():
        assert sha(ROOT/path) == expected, path
    for path, expected in summary['all_output_sha256'].items():
        assert sha(out/path) == expected, path
    assert summary['qualified_win_rate'] is None and not summary['live_trading_approved']
    assert not summary['risk_overlay_complete'] and not summary['model_retrained']
    assert sha(ROOT/'models_v3/bundle.joblib') == summary['frozen_model_sha256']
    old = json.loads((ROOT/'reports_v3/asr_v8/summary.json').read_text())
    for path, expected in old['all_output_sha256'].items():
        assert sha(base/'results'/path) == expected, path
    for fold in old['model_folds']:
        assert sha(ROOT/fold['file']) == fold['sha256']
    cases = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())['exit_cases']
    # Independent lookup: a future or same-date notice cannot suppress a decision.
    notices = {r['symbol']: r['delisting_period_published_date'] for r in cases
               if r.get('delisting_period_start') and r.get('delisting_period_published_date')}
    scores = pd.read_parquet(out/'scores.parquet').sort_values(['date','symbol']).reset_index(drop=True)
    original = pd.read_parquet(base/'results/predictions.parquet')
    cutoff = pd.to_datetime(original.symbol.map(notices))
    expected = original[cutoff.isna() | original.date.le(cutoff)].sort_values(['date','symbol']).reset_index(drop=True)
    pd.testing.assert_frame_equal(scores[['date','symbol']], expected[['date','symbol']], check_exact=True)
    for name in ['asr','ridge']:
        tolerance = float(np.finfo(np.float32).eps) if name == 'ridge' else 0.
        assert np.allclose(scores[name], expected[name], rtol=0, atol=tolerance), name
    group = scores.groupby('symbol', sort=False).indices
    features = json.loads((base/'feature_manifest.json').read_text())['results']
    records = {r['symbol']: r for r in json.loads((base/'manifest.json').read_text())['results'] if r['ok']}
    checked = 0
    for item in features:
        symbol = item['symbol']
        if symbol not in group:
            continue
        source = base/item['file']
        assert sha(source) == item['sha256']
        x = pd.read_parquet(source, columns=['date','rsi14','ret_1','ma_5','ma_20']).set_index('date')
        actual = scores.iloc[group[symbol]]
        x = x.loc[actual.date]
        reversal = np.where((x.rsi14 < .30) & (x.ret_1 > .01) & (x.ma_5 > 0), x.ret_1, np.nan)
        b = pd.read_parquet(base/records[symbol]['bars']['file'])
        b = b[b.candidate_interval].set_index('date')
        volume = b.volume_shares if 'volume_shares' in b else b.volume
        ratio = (volume / volume.shift().rolling(5).mean().replace(0,np.nan)).loc[actual.date]
        ma = (b.close/b.close.rolling(20).mean()-1).astype('float32')
        surge = np.where((x.ma_20 > 0) & (ma.shift().loc[actual.date] <= 0) & (ratio >= 2) &
                         (b.close.loc[actual.date] > b.open.loc[actual.date]), ratio, np.nan)
        assert np.array_equal(actual.tsp_reversal_adapted.to_numpy(), reversal, equal_nan=True), symbol
        assert np.array_equal(actual.tsp_volume_adapted.to_numpy(), surge, equal_nan=True), symbol
        checked += len(actual)
    assert checked == len(scores)
    benchmark = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv', parse_dates=['date'])
    sessions = pd.DatetimeIndex(benchmark.loc[benchmark.date.between('2013-01-01',spec['cutoff']), 'date'])
    signals = sessions[::5]
    selected_count, batches_count = 0, 0
    for name in spec['strategies']:
        candidates = scores[scores.date.isin(signals) & np.isfinite(scores[name])]
        wanted = candidates.sort_values(['date',name,'symbol'], ascending=[True,False,True]).groupby('date').head(20)
        selection = pd.read_csv(out/(name+'__selection.csv'), parse_dates=['date'], float_precision='round_trip')
        assert list(zip(selection.date,selection.symbol)) == list(zip(wanted.date,wanted.symbol))
        assert np.array_equal(selection.score.to_numpy(dtype=wanted[name].dtype), wanted[name].to_numpy())
        selected_count += len(selection)
        for slip in spec['execution']['slippage_bps']:
            trades = pd.read_csv(out/(name+'__'+str(slip)+'bps__batches.csv'),
                                 parse_dates=['signal_date','entry_date','exit_date','due_date'])
            for row in trades.itertuples():
                i = sessions.get_loc(row.entry_date)
                assert sessions[i-1] == row.signal_date and row.signal_date in signals
                if pd.notna(row.due_date):
                    assert sessions.get_loc(row.due_date) == i+5
                if row.symbol in notices:
                    assert row.entry_date <= pd.Timestamp(notices[row.symbol])
                if row.closed:
                    assert row.exit_date >= row.due_date
            batches_count += len(trades)
            closed = trades[trades.closed]
            saved = next(r['metrics'] for r in summary['runs'] if r['name']==name and r['slippage_bps']==slip)
            assert saved['closed_batches'] == len(closed)
            if len(closed):
                assert abs(saved['win_rate']-closed.net_return.gt(0).mean()) < 1e-12
    evidence = json.loads((pub/'causality_audit.json').read_text())
    assert evidence['status'] == 'PASS' and len(evidence['checks']) == 6
    assert {(r['kind'],r['cutoff']) for r in evidence['checks']} == {
        (kind,day) for kind in ['truncate','perturb'] for day in spec['causality_audit']['cutoffs']}
    assert all(r['status']=='PASS' and r['decision_rows']>0 for r in evidence['checks'])
    receipt = audit(out)
    result = dict(status='PASS', original_accounts_unchanged=12,
        original_output_hashes_unchanged=len(old['all_output_sha256']),
        original_weight_hashes_unchanged=len(old['model_folds']),
        eligible_and_rule_rows_independently_checked=checked,
        top20_selection_rows_checked=selected_count, batch_rows_checked=batches_count,
        accounts_checked=len(summary['runs']), ledger_audit=receipt,
        complete_physical_settlement=False, qualified_win_rate=None,
        source_sha256=sha(Path(__file__)),
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in pub.iterdir()
                         if p.is_file() and p.name!='independent_audit.json'})
    dump(pub/'independent_audit.json', result)
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    run()
