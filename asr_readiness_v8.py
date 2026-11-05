"""Publish coverage and measured compute parity even when upstream validation is blocked."""
import json
from pathlib import Path
import time

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_universe_v8 import DATA, SPEC, load_spec, load_intervals, read_status, cached_price
from asr_replay_v8 import PUBLISH, calendar, build_features, speed_benchmark


def run():
    spec=load_spec();identities=load_intervals();sessions=calendar()
    original=set(pd.read_csv(ROOT/'data_research/time_extension_v4/frozen_universe.csv').symbol)-set(spec['excluded_quality'])
    rows=[];complete=[];input_files={};failures=[]
    for identity in identities.to_dict('records'):
        symbol=identity['symbol'];saved=read_status(symbol);cached=None
        if saved and saved['ok']:
            complete.append(saved);b=pd.read_parquet(DATA/saved['bars']['file'])
            price=b[['date','raw_open','raw_high','raw_low','raw_close','volume','amount']].copy()
            source=saved['price_source'];input_files[saved['bars']['file']]=saved['bars']['sha256']
        else:
            cached=cached_price(symbol)
            if cached:
                raw,receipts=cached
                price=pd.DataFrame(raw['rows'],columns=raw['fields'])
                price['date']=pd.to_datetime(price.date)
                price=price.rename(columns={c:'raw_'+c for c in ['open','high','low','close']})
                for c in ['raw_open','raw_high','raw_low','raw_close','volume','amount']:
                    price[c]=pd.to_numeric(price[c].replace('',None),errors='coerce')
                source=raw['source'];input_files.update({v['file']:v['sha256'] for v in receipts})
            else:price=None;source=''
        ended=bool(identity['candidate_until_exclusive'] and identity['candidate_until_exclusive']<=spec['evaluation_start'])
        item=dict(symbol=symbol,original=symbol in original,price_available=price is not None,
            normalized_with_status_factor=bool(saved and saved['ok']),ended_before_evaluation=ended,
            source=source,rows=0,first=None,last=None,technical_candidate_pending_status=False)
        if price is not None:
            assert price.date.is_unique and price.date.is_monotonic_increasing
            assert price.date.between(spec['data_start'],spec['cutoff']).all()
            item.update(rows=len(price),first=str(price.date.min().date()),last=str(price.date.max().date()))
            inside=price[price.date.ge(identity['candidate_from'])]
            if identity['candidate_until_exclusive']:inside=inside[inside.date.lt(identity['candidate_until_exclusive'])]
            if len(inside)>250 and inside.date.iloc[-1]==sessions[-1]:
                last=inside.iloc[-1]
                item['technical_candidate_pending_status']=bool(symbol not in spec['excluded_quality'] and
                    last.volume>0 and inside.amount.tail(20).mean()>=30000000 and
                    last.raw_low>0 and last.raw_high>=max(last.raw_open,last.raw_close))
        if saved and not saved['ok'] and not saved.get('skipped'):
            failures.append(dict(symbol=symbol,last_error=saved['attempts'][-1]['error']))
        rows.append(item)
    PUBLISH.mkdir(parents=True,exist_ok=True)
    table=pd.DataFrame(rows);table.to_csv(PUBLISH/'readiness_by_symbol.csv',index=False)
    # This is a compute benchmark on completed sources, never a sampled market performance test.
    records,cold=build_features(dict(results=complete,requested=len(complete)),sessions)
    x=pd.concat([pd.read_parquet(DATA/r['file']) for r in records],ignore_index=True)
    speed=speed_benchmark(x,records[0]['features'],sessions)
    warm_records,warm=build_features(dict(results=complete,requested=len(complete)),sessions)
    speed.update(cold_feature_or_cache_seconds=cold,warm_feature_cache_check_seconds=warm,
        completed_source_subset_stocks=len(complete),cold_cache_hits=sum(v['cached'] for v in records),
        warm_cache_hits=sum(v['cached'] for v in warm_records),feature_rows=len(x),
        scope='Completed-source subset only; NOT a full3490-stock timing or market-return validation')
    feature_manifest=DATA/'feature_manifest.json'
    if feature_manifest.exists():feature_manifest.replace(DATA/'feature_manifest_partial_benchmark.json')
    pref=json.loads((DATA/'price_prefetch_manifest.json').read_text())
    result=dict(name='asr',status='PRICE_UNIVERSE_EXPANDED_FULL_REPLAY_BLOCKED_BY_SOURCE',
        spec_sha256=sha(SPEC),source_sha256=sha(Path(__file__)),
        universe_candidates=len(table),candidate_codes_at_cutoff=int(pd.read_csv(ROOT/'reports_v3/asr_v7/daily_candidate_counts.csv').candidate_codes.iloc[-1]),
        price_covered_codes=int(table.price_available.sum()),price_rows=int(table.rows.sum()),
        ended_before_evaluation_codes=int(table.ended_before_evaluation.sum()),
        price_missing_in_evaluation=table.loc[~table.price_available&~table.ended_before_evaluation,'symbol'].tolist(),
        complete_normalized_codes=len(complete),complete_original_codes=sum(v['symbol'] in original for v in complete),
        actual_scoreable_at_cutoff=int(x.date.eq(sessions[-1]).sum()),
        technical_price_liquidity_candidates_pending_ST=int(table.technical_candidate_pending_status.sum()),
        price_prefetch_seconds=pref['seconds'],prefetch_reported_success_includes_cached_and_skipped=pref['successful'],
        price_prefetch_manifest_sha256=sha(DATA/'price_prefetch_manifest.json'),
        compute_benchmark=speed,source_failures=failures,
        model_retrained=False,full_market_metrics_recomputed=False,qualified_live_win_rate=None,
        synchronized_asr_ridge_comparison_completed=False,live_trading_approved=False,
        input_hashes=input_files,
        limitations=['Price-only coverage is not ST, factor or PIT-qualified coverage',
            'Technical candidate count deliberately ignores unverified ST and cannot be advertised as scoreable universe',
            'Current complete-source subset is ordered by acquisition, not representative; do not backtest it as full-market evidence',
            'No new win rate or strategy improvement is claimed; legacy market metrics remain historical only',
            'Official Baostock concurrent-connection prohibition enforced after an initial execution error; login still times out and cause/release unconfirmed'])
    dump(PUBLISH/'readiness.json',result);dump(PUBLISH/'speed_partial.json',speed)
    print(json.dumps({k:v for k,v in result.items() if k not in ['input_hashes','source_failures']},ensure_ascii=False))
    return result


if __name__=='__main__':run()
