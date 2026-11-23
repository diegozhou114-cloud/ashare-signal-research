"""Build a fixed-universe ASR snapshot using the exact training adjustment.

Read only completed source snapshots; all outputs are new diagnostics. No source
network calls, training targets, parameter changes, or historical account replay.
"""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

import joblib
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_v53 import current_session, feature_row, name_reason, score_same_input
from asr_sina_factors_v79 import canonical_bars


def verified_source(file, spec_file):
    path, protocol = ROOT / file, ROOT / spec_file
    result = json.loads(path.read_text())
    if not result['source_complete'] or result['spec_sha256'] != sha(protocol):
        raise ValueError('A complete, unchanged registered source is required: ' + file)
    commit = result['registration_commit']
    if subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) != protocol.read_bytes():
        raise ValueError('Changed source registration')
    return result


def run(spec_file):
    spec = json.loads((ROOT / spec_file).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) != (ROOT / spec_file).read_bytes():
        raise ValueError('Canonical profile must be committed')
    for file, digest in spec['frozen_sha256'].items():
        if sha(ROOT / file) != digest:
            raise ValueError('Changed canonical input: ' + file)
    current_session(spec['end'], datetime.now(timezone.utc))
    raw = verified_source(spec['raw_summary'], spec['raw_protocol'])
    factors = verified_source(spec['factor_summary'], spec['factor_protocol'])
    universe = sorted((r for r in json.loads((ROOT / spec['universe']).read_text()) if r['reason'] is None),key=lambda r:r['symbol'])
    raw_map, factor_map = {r['symbol']:r for r in raw['records']},{r['symbol']:r for r in factors['records']}
    identities = {r['symbol'] for r in universe}
    if len(identities)!=3052 or identities!=raw_map.keys() or identities!=factor_map.keys():
        raise ValueError('Different current-source candidate sets')
    directory,public = ROOT/spec['data_directory'],ROOT/spec['report_directory']
    directory.mkdir(parents=True,exist_ok=False);public.mkdir(parents=True,exist_ok=False)
    records,parts,started_at,started = [],[],datetime.now(timezone.utc).isoformat(),time.monotonic()
    for row in universe:
        symbol=row['symbol'];prices,events=raw_map[symbol],factor_map[symbol]
        if sha(ROOT/prices['bars'])!=prices['bars_sha256'] or sha(events['factors'])!=events['factors_sha256']:
            raise ValueError('Changed raw/factor data: '+symbol)
        if sha(ROOT/events['source_response'])!=events['source_response_sha256']:
            raise ValueError('Changed factor response: '+symbol)
        bars=canonical_bars(pd.read_parquet(ROOT/prices['bars']),pd.read_parquet(events['factors']),spec['end'])
        path=directory/(symbol+'.parquet');bars.to_parquet(path,index=False,compression='zstd')
        record=dict(symbol=symbol,provider_name=prices['provider_name'],rows=len(bars),first=bars.date.iloc[0],last=bars.date.iloc[-1],
                    bars=str(path.relative_to(ROOT)),bars_sha256=sha(path),raw_source_sha256=prices['bars_sha256'],factor_source_sha256=events['factors_sha256'])
        values,reason=feature_row(bars,spec['end']);reason=name_reason(prices['provider_name']) or reason
        record['feature_exclusion_reason']=reason
        if reason is None:
            values['date'],values['symbol']=spec['end'],symbol
            values['turnover20']=float(bars.amount.tail(20).mean());parts.append(values)
        records.append(record)
        if len(records)%500==0:
            print(json.dumps(dict(canonical_pairs=len(records),feature_rows=len(parts))),flush=True)
    if not parts:
        raise ValueError('No technically eligible diagnostic rows')
    panel=pd.concat(parts,ignore_index=True).sort_values('symbol').reset_index(drop=True)
    panel.to_parquet(directory/'features.parquet',index=False)
    bundles={name:joblib.load(ROOT/file) for name,file in spec['models'].items()}
    if any(b['features']!=bundles['asr']['features'] for b in bundles.values()):
        raise ValueError('Three-model feature order mismatch')
    rankings={}
    for name,ranking in score_same_input(panel,bundles).items():
        path=public/(name+'__canonical_diagnostic_ranking.csv');ranking.to_csv(path,index=False)
        rankings[name]=dict(rows=len(ranking),file=str(path.relative_to(ROOT)),sha256=sha(path))
    current_session(spec['end'],datetime.now(timezone.utc))
    result=dict(phase='v79-training-convention-fixed3052-canonical-source-and-scoring',
                scope='FIXED_NOV13_COHORT_CURRENT_SOURCE_DIAGNOSTIC_ONLY',registration_commit=commit,
                spec_sha256=sha(ROOT/spec_file),started_at=started_at,finished_at=datetime.now(timezone.utc).isoformat(),elapsed_seconds=time.monotonic()-started,
                raw_summary_sha256=sha(ROOT/spec['raw_summary']),factor_summary_sha256=sha(ROOT/spec['factor_summary']),
                source_symbols=len(records),source_rows=sum(r['rows'] for r in records),current_feature_rows=len(panel),
                feature_exclusions=dict(Counter(r['feature_exclusion_reason'] for r in records if r['feature_exclusion_reason'])),
                adjustment='raw_OHLC_times_asof_unrounded_Sina_hfq_factor',
                features_sha256=sha(directory/'features.parquet'),rankings=rankings,records=records,
                new_http_requests=0,new_training_runs=0,new_account_replays=0,new_full_pool_signal_days=0,
                historical_st_complete=False,historical_pit_complete=False,current_complete_exchange_eligibility_certified=False,
                qualified_win_rate=None,whole_history_net_metrics=None)
    write_json(public/'summary.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='records'},ensure_ascii=False))
    return result


if __name__=='__main__':
    run(sys.argv[1])
