"""Offline independent-factor compatibility and frozen-model sensitivity.

No new prices, labels, fitting, account replay or operational source replacement.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_akshare_v80 import checked, committed, read
from asr_forward_v53 import feature_row


def factors_from_receipt(payload,symbol,cutoff):
    fields = ['code','dividOperateDate','foreAdjustFactor','backAdjustFactor','adjustFactor']
    if (payload['fields'] != fields or payload['error_code'] != '0' or payload['symbol'] != symbol
        or payload['end'] < cutoff):
        raise ValueError('Unqualified factor identity, schema, result or coverage cutoff')
    frame = pd.DataFrame(payload['rows'],columns=fields)
    if frame.empty or not frame.code.eq(symbol[:2]+'.'+symbol[2:]).all():
        raise ValueError('Empty or mismatched factor identities')
    frame = frame.rename(columns={'dividOperateDate':'date','backAdjustFactor':'factor'})[['date','factor']]
    dates = pd.to_datetime(frame.date,errors='raise').dt.strftime('%Y-%m-%d')
    if dates.tolist() != frame.date.tolist() or dates.duplicated().any() or not dates.is_monotonic_increasing or dates.max() > payload['end']:
        raise ValueError('Invalid, duplicate, unordered or future factor dates')
    frame['factor'] = pd.to_numeric(frame.factor,errors='raise')
    if not np.isfinite(frame.factor).all() or frame.factor.le(0).any():
        raise ValueError('Invalid independent factor values')
    return frame[frame.date.le(cutoff)].reset_index(drop=True)


def align_factors(dates,factors):
    if dates != sorted(set(dates)):
        raise ValueError('Original price dates must be ordered and unique')
    left = pd.DataFrame(dict(date=pd.to_datetime(dates)))
    right = factors.assign(date=pd.to_datetime(factors.date))
    return pd.merge_asof(left,right,on='date',direction='backward').factor.to_numpy(dtype=float)


def factor_diagnostics(reference,candidate):
    reference,candidate = np.asarray(reference,dtype=float),np.asarray(candidate,dtype=float)
    if len(reference) != len(candidate) or not len(reference):
        raise ValueError('Need equal nonempty factor arrays')
    if not np.isfinite(reference).all() or (reference <= 0).any():
        raise ValueError('Invalid reference factors')
    known = np.isfinite(candidate) & (candidate > 0)
    result = dict(compared_rows=int(known.sum()),uncovered_rows=int((~known).sum()),
                  exact_equal_rows=int((reference[known] == candidate[known]).sum()),
                  max_direct_relative_difference=None,first_known_reference_per_candidate_scale=None,
                  max_anchor_normalized_relative_difference=None,anchor_shape_close_all=None)
    if known.any():
        first = np.flatnonzero(known)[0]
        scale = reference[first]/candidate[first]
        anchored = candidate[known]*scale
        result.update(max_direct_relative_difference=float(np.max(np.abs(candidate[known]/reference[known]-1))),
            first_known_reference_per_candidate_scale=float(scale),
            max_anchor_normalized_relative_difference=float(np.max(np.abs(anchored/reference[known]-1))),
            anchor_shape_close_all=bool(np.isclose(anchored,reference[known],rtol=1e-12,atol=0).all()) if known.all() else None)
    return result


def compare_one(item):
    """Use identical original raw bars; never infer independent factors past cutoff."""
    symbol,cutoff = item['symbol'],item['cutoff']
    base = dict(symbol=symbol,comparison_cutoff=cutoff,feature_status='UNKNOWN',independent_factor_live_fallback_qualified=False)
    if not item.get('independent'):
        return dict(base,status='NO_PRESERVED_INDEPENDENT_FACTOR'),None,None,None
    path = checked(item['independent']['file'],item['independent']['sha256'])
    payload = json.loads(gzip.decompress(path.read_bytes()))
    reference = pd.read_parquet(checked(item['reference']['bars'],item['reference']['bars_sha256']))
    reference = reference[reference.date.between(item['start'],cutoff)].reset_index(drop=True)
    if reference.empty:
        return dict(base,status='NO_OVERLAPPING_REFERENCE_BARS'),None,None,None
    factors = factors_from_receipt(payload,symbol,cutoff)
    independent = align_factors(reference.date.tolist(),factors)
    stats = factor_diagnostics(reference.adjust_factor.to_numpy(),independent)
    daily = reference[['date','adjust_factor']].rename(columns={'adjust_factor':'reference_factor'}).assign(symbol=symbol,independent_factor=independent)
    daily['independent_covered'] = np.isfinite(independent) & (independent > 0)
    result = dict(base,status='OVERLAP_COMPARISON',independent_receipt=item['independent']['file'],
        independent_receipt_sha256=item['independent']['sha256'],reference_bars=item['reference']['bars'],
        reference_bars_sha256=item['reference']['bars_sha256'],independent_snapshot_end=payload['end'],
        reference_first=reference.date.iloc[0],reference_last=reference.date.iloc[-1],reference_rows=len(reference),**stats)
    if stats['uncovered_rows']:
        result['feature_status'] = 'INDEPENDENT_FACTOR_UNCOVERED_NO_BACKFILL'
        return result,daily,None,None
    alternative = reference.copy()
    for column in ['open','close','high','low']:
        alternative[column] = alternative['raw_'+column]*independent
    original,reason = feature_row(reference,cutoff)
    changed,other_reason = feature_row(alternative,cutoff)
    if reason != other_reason:
        raise ValueError('Price-only change altered source-independent eligibility')
    if reason:
        result['feature_status'] = reason
        return result,daily,None,None
    if not original.columns.equals(changed.columns):
        raise ValueError('Feature schemas changed')
    a,b = original.to_numpy(),changed.to_numpy()
    same_nan = np.isnan(a) == np.isnan(b)
    finite = np.isfinite(a) & np.isfinite(b)
    result.update(feature_status='COMMON_ORIGINAL66_FLOAT32',
        exact_equal_feature_cells=int(((a == b) | (np.isnan(a) & np.isnan(b))).sum()),
        feature_nan_pattern_equal=bool(same_nan.all()),max_absolute_feature_difference=float(np.max(np.abs(a[finite]-b[finite]))) if finite.any() else None)
    for frame in [original,changed]:
        frame['symbol'],frame['date'] = symbol,cutoff
        frame['turnover20'] = float(reference.amount.tail(20).mean())
    return result,daily,original,changed


def score_comparison(original,alternative,bundles):
    if set(bundles) != {'asr','ridge','asr_ranker_v58'}:
        raise ValueError('All three frozen models required')
    if original.symbol.tolist() != alternative.symbol.tolist() or not original.date.equals(alternative.date):
        raise ValueError('Different factor-comparison denominators')
    columns = list(bundles['asr']['features'])
    output,rankings = {},{}
    for name,bundle in bundles.items():
        if list(bundle['features']) != columns or len(columns) != 66:
            raise ValueError('Changed three-model features')
        frames = []
        for label,panel in [('sina_reference',original),('baostock_historical',alternative)]:
            if any(panel[c].dtype != np.dtype('float32') for c in columns):
                raise ValueError('Changed feature precision')
            scores = np.asarray(bundle['model'].predict(panel[columns]),dtype=float)
            if len(scores) != len(panel) or not np.isfinite(scores).all():
                raise ValueError('Invalid frozen model scores')
            frame = panel[['date','symbol']].assign(score=scores)
            frames.append(frame)
            rankings[name+'__'+label] = frame.sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        a,b = [f.score.to_numpy() for f in frames]
        left,right = [rankings[name+'__'+label] for label in ['sina_reference','baostock_historical']]
        correlation = pd.Series(a).corr(pd.Series(b),method='spearman') if len(set(a)) > 1 and len(set(b)) > 1 else np.nan
        output[name] = dict(candidates=len(original),exact_equal_scores=int((a == b).sum()),
            max_absolute_score_difference=float(np.max(np.abs(a-b))),spearman_score_correlation=float(correlation) if np.isfinite(correlation) else None,
            complete_ranking_equal=left.symbol.tolist() == right.symbol.tolist(),top20_overlap=len(set(left.symbol.head(20)) & set(right.symbol.head(20))),
            future_return_rank_ic=None,trading_win_rate=None)
    return output,rankings


def run(protocol):
    committed(ROOT / protocol); spec = read(protocol)
    for path,digest in spec['frozen_sha256'].items():
        checked(path,digest)
    directory,public = ROOT / spec['data_directory'],ROOT / spec['report_directory']
    if directory.exists() or public.exists():
        raise FileExistsError('Factor diagnostic run already reserved')
    directory.mkdir(parents=True);public.mkdir(parents=True)
    items = read(spec['inventory'])
    if [r['symbol'] for r in items] != spec['requested_symbols']:
        raise ValueError('Original comparison pool changed')
    rows,daily,original,alternative = [],[],[],[]
    with ProcessPoolExecutor(max_workers=spec['workers']) as pool,(public / 'progress.jsonl').open('x') as ledger:
        for result,observations,a,b in pool.map(compare_one,items,chunksize=8):
            rows.append(result);ledger.write(json.dumps(result,ensure_ascii=False,allow_nan=False)+'\n');ledger.flush()
            if observations is not None:daily.append(observations)
            if a is not None:original.append(a);alternative.append(b)
            if len(rows)%200 == 0 or len(rows) == len(items):
                print('FACTOR_COMPARISON',len(rows),'/',len(items),'feature_pairs',len(original),flush=True)
    pd.DataFrame(rows).to_csv(public / 'coverage.csv',index=False)
    pd.concat(daily,ignore_index=True).to_parquet(directory / 'factor_overlap.parquet',index=False)
    panels = {}
    for label,parts in [('sina_reference',original),('baostock_historical',alternative)]:
        panel = pd.concat(parts,ignore_index=True).sort_values('symbol').reset_index(drop=True)
        path = directory / (label+'_features.parquet');panel.to_parquet(path,index=False)
        panels[label] = dict(file=str(path.relative_to(ROOT)),sha256=sha(path),rows=len(panel))
    bundles = {name:joblib.load(ROOT / path) for name,path in spec['models'].items()}
    comparisons,rankings = score_comparison(pd.read_parquet(ROOT / panels['sina_reference']['file']),pd.read_parquet(ROOT / panels['baostock_historical']['file']),bundles)
    ranking_files = {}
    for name,frame in rankings.items():
        path = public / (name+'_ranking.csv');frame.to_csv(path,index=False)
        ranking_files[name] = dict(file=str(path.relative_to(ROOT)),sha256=sha(path))
    overlap = [r for r in rows if r['status'] == 'OVERLAP_COMPARISON']
    result = dict(phase='v82-preserved-independent-factor-compatibility-diagnostic',generated_at=datetime.now(timezone.utc).isoformat(),
        protocol=protocol,protocol_sha256=sha(ROOT / protocol),requested=len(items),records=len(rows),
        comparison_start=spec['start'],comparison_end=spec['end'],current_day=spec['current_day'],
        preserved_independent_sources=sum(bool(r.get('independent')) for r in items),factor_overlap_symbols=len(overlap),
        factor_overlap_rows=sum(r['compared_rows'] for r in overlap),uncovered_factor_rows=sum(r['uncovered_rows'] for r in overlap),
        exact_factor_equal_symbols=sum(r['exact_equal_rows'] == r['reference_rows'] for r in overlap),
        anchor_shape_close_symbols=sum(r['anchor_shape_close_all'] is True for r in overlap),
        common_feature_symbols=len(original),comparisons=comparisons,panels=panels,rankings=ranking_files,
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for base in [directory,public] for p in base.rglob('*') if p.is_file()},
        independent_factor_live_fallback_qualified=False,source_replacement_enabled=False,
        known_current_20261117_factor_coverage=False,new_http_requests=0,new_training_runs=0,new_account_replays=0,
        new_signal_days=0,qualified_win_rate=None,whole_history_net_metrics=None)
    write_json(public / 'summary.json',result)
    return public / 'summary.json'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__);parser.add_argument('protocol')
    print(str(run(parser.parse_args().protocol).relative_to(ROOT)))
