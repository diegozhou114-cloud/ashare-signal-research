"""Independent NumPy-asof reconstruction of the v82 preserved-source study."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_forward_v53 import feature_row  # Frozen pure formula; no collector/replay.


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def verify(protocol):
    spec = read(protocol);public = ROOT / spec['report_directory'];directory = ROOT / spec['data_directory']
    summary = read(public / 'summary.json')
    assert summary['protocol'] == protocol and summary['protocol_sha256'] == sha(protocol)
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path,digest in spec['frozen_sha256'].items():
        assert sha(path) == digest,path
    for path,digest in summary['evidence_sha256'].items():
        assert sha(path) == digest,path
    inventory = read(spec['inventory'])
    records = [json.loads(line) for line in (public / 'progress.jsonl').read_text().splitlines()]
    assert len(inventory) == len(records) == summary['requested'] == summary['records'] == 3052
    assert [r['symbol'] for r in inventory] == [r['symbol'] for r in records] == spec['requested_symbols']
    assert len(set(spec['requested_symbols'])) == 3052
    csv = pd.read_csv(public / 'coverage.csv')
    assert csv.symbol.tolist() == spec['requested_symbols']
    observed = pd.read_parquet(directory / 'factor_overlap.parquet')
    grouped = {s:f.reset_index(drop=True) for s,f in observed.groupby('symbol',sort=False)}
    panels = {label:pd.read_parquet(ROOT / row['file']) for label,row in summary['panels'].items()}
    assert set(panels) == {'sina_reference','baostock_historical'}
    assert panels['sina_reference'].symbol.tolist() == panels['baostock_historical'].symbol.tolist()
    assert panels['sina_reference'].date.eq(spec['end']).all()
    indexed = {name:p.set_index('symbol') for name,p in panels.items()}
    counts = dict(preserved=0,overlap=0,rows=0,uncovered=0,exact=0,shape=0,features=0)
    eligible = []
    for i,(item,result) in enumerate(zip(inventory,records),1):
        symbol = item['symbol']
        assert item['cutoff'] == result['comparison_cutoff'] == spec['end'] == '2026-10-23'
        assert item['start'] == spec['start'] == '2025-01-01'
        assert not result['independent_factor_live_fallback_qualified']
        if item['independent'] is None:
            assert result['status'] == 'NO_PRESERVED_INDEPENDENT_FACTOR' and result['feature_status'] == 'UNKNOWN'
            assert symbol not in grouped
            continue
        counts['preserved'] += 1
        source = item['independent'];assert sha(source['file']) == source['sha256']
        payload = json.loads(gzip.decompress((ROOT / source['file']).read_bytes()))
        assert payload['symbol'] == symbol and payload['error_code'] == '0' and payload['end'] >= spec['end']
        assert payload['fields'] == ['code','dividOperateDate','foreAdjustFactor','backAdjustFactor','adjustFactor']
        assert all(r[0] == symbol[:2]+'.'+symbol[2:] for r in payload['rows'])
        dates = [r[1] for r in payload['rows']]
        values = pd.to_numeric(pd.Series([r[3] for r in payload['rows']]),errors='raise').to_numpy(dtype=float)
        assert dates == sorted(set(dates)) and all(d <= payload['end'] for d in dates)
        assert all(datetime.fromisoformat(d).date().isoformat() == d for d in dates)
        assert np.isfinite(values).all() and (values > 0).all()
        mask = np.asarray(dates) <= spec['end'];fd,fv = np.asarray(dates)[mask],values[mask]
        reference = item['reference'];assert sha(reference['bars']) == reference['bars_sha256']
        bars = pd.read_parquet(ROOT / reference['bars'])
        bars = bars[bars.date.between(spec['start'],spec['end'])].reset_index(drop=True)
        if bars.empty:
            assert result['status'] == 'NO_OVERLAPPING_REFERENCE_BARS'
            continue
        assert result['status'] == 'OVERLAP_COMPARISON'
        assert not bars.date.duplicated().any() and bars.date.is_monotonic_increasing
        ref = bars.adjust_factor.to_numpy(dtype=float)
        assert np.isfinite(ref).all() and (ref > 0).all()
        pos = np.searchsorted(fd,bars.date.to_numpy(),side='right')-1
        candidate = np.full(len(bars),np.nan)
        if len(fv):candidate[pos >= 0] = fv[pos[pos >= 0]]
        known = np.isfinite(candidate) & (candidate > 0)
        counts['overlap'] += 1;counts['rows'] += int(known.sum());counts['uncovered'] += int((~known).sum())
        exact = int((candidate[known] == ref[known]).sum())
        assert result['compared_rows'] == int(known.sum()) and result['uncovered_rows'] == int((~known).sum())
        assert result['exact_equal_rows'] == exact and result['reference_rows'] == len(bars)
        assert result['reference_first'] == bars.date.iloc[0] and result['reference_last'] == bars.date.iloc[-1]
        counts['exact'] += exact == len(bars)
        if known.any():
            anchor = np.flatnonzero(known)[0];scale = ref[anchor]/candidate[anchor]
            direct = float(np.max(np.abs(candidate[known]/ref[known]-1)))
            scaled = candidate[known]*scale
            relative = float(np.max(np.abs(scaled/ref[known]-1)))
            close = bool(np.isclose(scaled,ref[known],rtol=1e-12,atol=0).all()) if known.all() else None
            assert result['max_direct_relative_difference'] == direct
            assert result['first_known_reference_per_candidate_scale'] == scale
            assert result['max_anchor_normalized_relative_difference'] == relative
            assert result['anchor_shape_close_all'] is close
            counts['shape'] += close is True
        daily = grouped[symbol]
        assert daily.date.tolist() == bars.date.tolist() and daily.symbol.eq(symbol).all()
        np.testing.assert_equal(daily.reference_factor.to_numpy(),ref)
        np.testing.assert_equal(daily.independent_factor.to_numpy(),candidate)
        np.testing.assert_equal(daily.independent_covered.to_numpy(),known)
        if not known.all():
            assert result['feature_status'] == 'INDEPENDENT_FACTOR_UNCOVERED_NO_BACKFILL'
            continue
        alternate = bars.copy()
        for c in ['open','close','high','low']:
            np.testing.assert_equal(bars[c].to_numpy(),bars['raw_'+c].to_numpy()*ref)
            alternate[c] = bars['raw_'+c]*candidate
        a,reason = feature_row(bars,spec['end'])
        b,reason_b = feature_row(alternate,spec['end'])
        assert reason == reason_b
        if reason:
            assert result['feature_status'] == reason
            assert symbol not in indexed['sina_reference'].index
            continue
        assert result['feature_status'] == 'COMMON_ORIGINAL66_FLOAT32'
        counts['features'] += 1;eligible.append(symbol)
        columns = a.columns.tolist()
        assert len(columns) == 66
        av,bv = a.to_numpy(),b.to_numpy();finite = np.isfinite(av) & np.isfinite(bv)
        assert result['exact_equal_feature_cells'] == int(((av == bv) | (np.isnan(av) & np.isnan(bv))).sum())
        assert result['feature_nan_pattern_equal'] == bool((np.isnan(av) == np.isnan(bv)).all())
        assert result['max_absolute_feature_difference'] == (float(np.max(np.abs(av[finite]-bv[finite]))) if finite.any() else None)
        for label,expected in [('sina_reference',a),('baostock_historical',b)]:
            assert all(panels[label][c].dtype == np.dtype('float32') for c in columns)
            actual = indexed[label].loc[[symbol],columns].reset_index(drop=True)
            pd.testing.assert_frame_equal(actual,expected,check_exact=True)
            assert indexed[label].loc[symbol,'turnover20'] == float(bars.amount.tail(20).mean())
        if i%400 == 0:print('INDEPENDENT_FACTOR_AUDIT',i,'/',len(inventory),flush=True)
    assert eligible == panels['sina_reference'].symbol.tolist()
    assert counts == dict(preserved=summary['preserved_independent_sources'],overlap=summary['factor_overlap_symbols'],rows=summary['factor_overlap_rows'],
        uncovered=summary['uncovered_factor_rows'],exact=summary['exact_factor_equal_symbols'],shape=summary['anchor_shape_close_symbols'],features=summary['common_feature_symbols'])
    original,alternative = panels['sina_reference'],panels['baostock_historical']
    model_metrics = {}
    for name,path in spec['models'].items():
        bundle = joblib.load(ROOT / path);features = bundle['features']
        a,b = [np.asarray(bundle['model'].predict(panel[features]),dtype=float) for panel in [original,alternative]]
        assert np.isfinite(a).all() and np.isfinite(b).all()
        pairs = []
        for label,panel,scores in [('sina_reference',original,a),('baostock_historical',alternative,b)]:
            expected = panel[['date','symbol']].assign(score=scores).sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
            row = summary['rankings'][name+'__'+label];assert sha(row['file']) == row['sha256']
            pd.testing.assert_frame_equal(pd.read_csv(ROOT / row['file']),expected,check_exact=False,rtol=1e-14,atol=1e-14)
            pairs.append(expected)
        correlation = pd.Series(a).corr(pd.Series(b),method='spearman') if len(set(a)) > 1 and len(set(b)) > 1 else np.nan
        metrics = dict(candidates=len(original),exact_equal_scores=int((a == b).sum()),max_absolute_score_difference=float(np.max(np.abs(a-b))),
            spearman_score_correlation=float(correlation) if np.isfinite(correlation) else None,
            complete_ranking_equal=pairs[0].symbol.tolist() == pairs[1].symbol.tolist(),
            top20_overlap=len(set(pairs[0].symbol.head(20)) & set(pairs[1].symbol.head(20))),future_return_rank_ic=None,trading_win_rate=None)
        assert metrics == summary['comparisons'][name]
        model_metrics[name] = metrics
    assert not summary['source_replacement_enabled'] and not summary['independent_factor_live_fallback_qualified']
    assert not summary['known_current_20261117_factor_coverage']
    assert summary['new_http_requests'] == summary['new_training_runs'] == summary['new_account_replays'] == summary['new_signal_days'] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    preserved = read('data_research/asr_v64/continuation_v81_quote_eval_audited_20261117.json')
    for mapping in [preserved['protected_code_sha256'],preserved['artifact_sha256']]:
        for path,digest in mapping.items():assert sha(path) == digest,path
    assert sha('research/macos_sim_probe.swift') == preserved['unrelated_swift_sha256']
    output = dict(status='PASS_PRESERVED_FACTOR_PARITY_AND_FROZEN_MODEL_SENSITIVITY',verified_at=datetime.now(timezone.utc).isoformat(),
        verifier_sha256=sha(Path(__file__)),summary_sha256=sha(public / 'summary.json'),counts=counts,models=model_metrics,
        independently_recomputed_original_feature_rows=counts['features'],independently_recomputed_alternative_feature_rows=counts['features'],
        asof_method='independent numpy.searchsorted, not evaluator pandas.merge_asof',new_http_requests=0,new_training_runs=0,
        source_replacement_enabled=False,independent_factor_live_fallback_qualified=False,qualified_win_rate=None)
    with (public / 'factor_parity_audit.json').open('x') as handle:
        json.dump(output,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1])
