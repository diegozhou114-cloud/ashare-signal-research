"""Frozen v8 holding exposures and primary-backed physical accounting checks."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT,dump,sha
from asr_replay_v8 import calendar
from asr_subset_v8 import verified_subset
from asr_universe_v8 import DATA
from asr_settlement_v7_scenarios import verified_inputs
from asr_historical_universe import load_lineages
from settlement_bridge_v9 import replay_event_orders,require_model_qualification

SPEC=ROOT/'research/asr_v9_settlement_bridge.json'
PUB=ROOT/'reports_v3/asr_v9'
OUT=ROOT/'data_research/asr_v9/settlement'
V8=DATA/'results_source_complete_subset'


def holding_exposures(events,batches,cutoff):
    x=events.merge(batches[['symbol','batch_id','entry_date','exit_date']],on='symbol')
    entry=pd.to_datetime(x.entry_date);exit=pd.to_datetime(x.exit_date)
    record=pd.to_datetime(x.record_date)
    ex=pd.to_datetime(x.ex_date)
    exact=record.notna() & record.le(cutoff) & entry.le(record) & (exit.isna()|exit.gt(record))
    proxy=record.isna() & ex.le(cutoff) & entry.lt(ex) & (exit.isna()|exit.ge(ex))
    x=x[exact|proxy].copy()
    x['entitlement_evidence']=np.where(pd.to_datetime(x.record_date).notna(),'candidate_record_close','factor_proxy_only')
    return x


def registry_events(manifest,primary):
    qualification=json.loads((ROOT/'reports_v3/asr_v6/data_qualification.json').read_text())
    path=ROOT/'data_research/asr_v6/qualified/corporate_action_candidates.csv'
    if sha(path)!=qualification['output_sha256'][path.name]:raise ValueError('Changed action candidates')
    candidates=pd.read_csv(path).replace({np.nan:None})
    candidates=candidates[candidates.in_evaluation_window.eq(True)]
    rows=[];bar_files={};known={(e['symbol'],e['ex_date']):e for e in primary}
    for record in manifest['results']:
        if not record['ok']:continue
        symbol=record['symbol'];p=DATA/record['bars']['file'];bar_files[symbol]=p
        b=pd.read_parquet(p,columns=['date','adjust_factor'])
        c=candidates[candidates.symbol.eq(symbol)].copy()
        dates={str(v):g for v,g in c.groupby('ex_date')}
        f=b.adjust_factor/b.adjust_factor.shift()-1
        changes=b.loc[f.abs().gt(1e-5)&b.date.ge('2013-01-01')].copy()
        factor_dates=set(changes.date.dt.strftime('%Y-%m-%d'))
        for day in sorted(set(dates)|factor_dates):
            g=dates.get(day,pd.DataFrame());verified=known.get((symbol,day))
            records=set(g.record_date.dropna()) if len(g) else set()
            record_date=verified['record_date'] if verified else next(iter(records)) if len(records)==1 else None
            issues=[]
            if verified is None:issues.append('primary_event_not_verified')
            if len(g)>1:issues.append('multiple_candidate_rows')
            if record_date is None:issues.append('record_date_unknown')
            if len(g):
                for issue in g.issues.dropna():issues.extend(str(issue).split('|'))
            rows.append(dict(symbol=symbol,ex_date=day,record_date=record_date,
                factor_change_observed=day in factor_dates,candidate_rows=len(g),
                primary_event_verified=verified is not None,
                primary_event_id=verified['event_id'] if verified else '',
                candidate_ids='|'.join(g.event_id) if len(g) else '',
                issues='|'.join(sorted(set(issues)))))
    return pd.DataFrame(rows),bar_files,path


def run():
    spec=json.loads(SPEC.read_text());summary_path=ROOT/'reports_v3/asr_v8/source_complete_subset/summary.json'
    if sha(summary_path)!=spec['inputs']['summary_sha256']:raise ValueError('Changed fixed v8 results')
    summary=json.loads(summary_path.read_text())
    for name,digest in summary['all_output_sha256'].items():
        if sha(V8/name)!=digest:raise ValueError('Changed v8 output '+name)
    OUT.mkdir(parents=True,exist_ok=False);PUB.mkdir(parents=True,exist_ok=True)
    primary=verified_inputs();manifest=verified_subset();sessions=calendar()
    events,bar_files,candidate_file=registry_events(manifest,primary)
    parts=[];overdue=[];accounts={}
    for account in summary['runs']:
        key=account['id'];path=V8/(key+'__batches.csv');b=pd.read_csv(path,parse_dates=['entry_date','exit_date'])
        accounts[key]=b
        x=holding_exposures(events,b,sessions[-1]);x['account']=key;parts.append(x)
        o=b[~b.closed & b.overdue.eq(True)].copy();o['account']=key;overdue.append(o)
    exposed=pd.concat(parts,ignore_index=True)
    unique=exposed.drop_duplicates(['symbol','ex_date']).sort_values(['ex_date','symbol'])
    exposed.to_csv(OUT/'holding_event_exposures.csv',index=False)
    unique.to_csv(PUB/'event_priority.csv',index=False)
    pd.concat(overdue,ignore_index=True).to_csv(PUB/'overdue_positions.csv',index=False)
    results=[];skipped=[];lineages=load_lineages()
    for event in sorted(primary,key=lambda e:(e['ex_date'],e['symbol'])):
        symbol=event['symbol'];record=pd.Timestamp(event['record_date'])
        # Only actual primary5bp exposures, for BOTH pools and BOTH models. Quantity
        # comes from the original buy receipt, never a chosen winning trade.
        for account in summary['runs']:
            if account['slippage_bps']!=5:continue
            key=account['id'];b=accounts[key]
            selected=b[b.symbol.eq(symbol)&b.entry_date.le(record)&
                       (b.exit_date.isna()|b.exit_date.gt(record))]
            for batch in selected.itertuples():
                ident=dict(account=key,event_id=event['event_id'],batch_id=int(batch.batch_id),symbol=symbol)
                if pd.isna(batch.exit_date) or (batch.exit_date-batch.entry_date).days>28:
                    skipped.append(ident|dict(reason='Open or beyond28calendar-day supported scope'));continue
                end=max(batch.exit_date,pd.Timestamp(event['pay_date']))
                if end>sessions[-1]:skipped.append(ident|dict(reason='Pay date outside snapshot'));continue
                clock=sessions[(sessions>=batch.entry_date)&(sessions<=end)]
                # The fixture must include every known candidate/factor exposure in
                # this interval. A single reviewed event never proves no others exist.
                related=holding_exposures(events,pd.DataFrame([batch._asdict()]),sessions[-1])
                if len(related)!=1 or not related.primary_event_verified.all():
                    skipped.append(ident|dict(reason='Multiple or unverified known event exposures'));continue
                orders=pd.read_csv(V8/(key+'__orders.csv'),parse_dates=['date'])
                buy=orders[orders.batch_id.eq(batch.batch_id)&orders.side.eq('buy')&orders.filled_qty.gt(0)]
                if len(buy)!=1:raise ValueError('Ambiguous original buy')
                quantity=buy.filled_qty.iloc[0]
                frame=pd.read_parquet(bar_files[symbol])
                fixed=[dict(date=batch.entry_date,symbol=symbol,side='buy',quantity=quantity),
                       dict(date=batch.exit_date,symbol=symbol,side='sell',quantity='all')]
                try:
                    fixture=replay_event_orders(fixed,{symbol:frame},clock,[event],lineages,
                                               initial_cash=200000,slippage_bps=5)
                    # Separate same-symbol batches can share tax lots in the actual
                    # continuous account. These are standalone exposure fixtures.
                    results.append(ident|dict(quantity=int(quantity),entry_date=str(batch.entry_date.date()),
                        exit_date=str(batch.exit_date.date()),initial_cash_cny=200000,
                        isolated_exposure_not_continuous_account=True,
                        synthetic_reference_pnl_cny=float(batch.pnl),**fixture))
                except ValueError as exc:skipped.append(ident|dict(reason=str(exc)))
    dump(OUT/'physical_exposure_fixtures.json',results)
    evidence=dict(complete_event_coverage=False,strict_pit=False,exit_risk_coverage=False,
                  all_action_types_supported=False,historical_fees_verified=False)
    try:require_model_qualification(evidence)
    except ValueError as exc:block=str(exc)
    else:raise AssertionError('Full physical replay incorrectly qualified')
    result=dict(name='asr',status='PARTIAL_PHYSICAL_BRIDGE_FULL_MODEL_BLOCKED',spec_sha256=sha(SPEC),
        source_sha256={p:sha(ROOT/p) for p in ['asr_settlement_v9.py','settlement_bridge_v9.py','settlement_v7.py']},
        inputs_sha256={str(p.relative_to(ROOT)):sha(p) for p in [summary_path,candidate_file,DATA/'subset_manifest.json']},
        v8_accounts=len(accounts),holding_event_rows=len(exposed),unique_observed_events=len(unique),
        primary_verified_observed_events=int(unique.primary_event_verified.sum()),
        unverified_observed_events=int((~unique.primary_event_verified).sum()),
        proxy_only_exposure_rows=int(exposed.entitlement_evidence.eq('factor_proxy_only').sum()),
        primary_catalog_events=len(primary),physical_exposure_fixtures=len(results),skipped=skipped,
        qualification=evidence,full_model_block_reason=block,model_retrained=False,factors_changed=False,
        new_qualified_win_rate=None,live_trading_approved=False,
        selection='All12 frozen v8 accounts; primary-event standalone exposures from all four5bps accounts, not PnL-selected',
        limits=['Event/factor observations are a lower bound on missing coverage, not a complete action catalog',
                'Standalone exposure fixtures are not resizable200k strategies or continuous FIFO tax accounts',
                '200k standalone fixtures preserve original buy quantities; unaffordable compounded-account exposures are skipped explicitly',
                'Reference synthetic PnL cannot identify full-strategy real-cash performance'],
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in list(OUT.iterdir())+
                       [PUB/'event_priority.csv',PUB/'overdue_positions.csv'] if p.is_file()})
    dump(PUB/'settlement_bridge.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ['skipped','inputs_sha256','source_sha256','output_sha256']},ensure_ascii=False))
    return result


if __name__=='__main__':run()
