"""v95a: preserve v95; compare unordered stale-mark diagnostics canonically."""
from datetime import datetime, timezone
from datetime import time as clock_time
import gzip
from importlib.metadata import version
import json
import socket
import subprocess
import sys
import time
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_net_cohorts_v94 import BoundedFrames, COSTS, MODELS, cash_event, clean, common_comparisons, read
from cash_settlement import money, number
from physical_replay_v95 import PhysicalReplay


def no_trade_fact(facts, anchor, symbol, day):
    """Only audited primary/supplement episodes; never cover an ambiguous first open."""
    for row in facts.get((anchor,symbol),[]):
        if (row['exit_evidence_origin'] not in ('PRIMARY','SUPPLEMENT') or
                row['exit_scope'] != 'AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY'):
            continue
        start,bound = row['exit_start_date'],row['exit_bound_date']
        if not start or not bound or not start <= day <= bound:
            continue
        if day == start:
            if row['exit_start_precision'] != 'OPEN':
                continue
            if row['exit_start_session_local'] not in ('','OPEN','MORNING_OPEN'):
                continue
            stated_time = row['exit_start_time_local']
            if stated_time:
                try:
                    if clock_time.fromisoformat(stated_time) > clock_time(9,15):
                        continue
                except ValueError:
                    continue
        if day == bound and row['exit_bound_kind'] != 'CONFIRMED_THROUGH_INCLUSIVE':
            continue
        if row['exit_bound_kind'] not in ('RESUMPTION_EXCLUSIVE','CONFIRMED_THROUGH_INCLUSIVE'):
            continue
        return dict(origin=row['exit_evidence_origin'],start=start,bound=bound,
                    bound_kind=row['exit_bound_kind'],claim_id=row['exit_claim_id'],
                    reason='AUDITED_SUSPENSION_PROVES_NO_SALE_NOT_AN_EXECUTABLE_EXIT')
    return None


def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
    replay = PhysicalReplay(sessions,picks,model,bps,frames,catalog,cash,observations,mixed_events=mixed)
    summary,equity,orders,batches,candidates = replay.run()
    anchor = str(sessions[0].date())
    unknown, explained = [], []
    for pick in replay.signals.itertuples():
        day = sessions[1]; frame = frames[pick.symbol]
        if day not in frame.index:
            unknown.append(dict(symbol=pick.symbol,date=str(day.date()),reason='ENTRY_BAR_MISSING'))
        else:
            row = frame.loc[day]
            if any(pd.isna(row.get(k)) for k in ['is_suspended','is_st','candidate_interval']):
                unknown.append(dict(symbol=pick.symbol,date=str(day.date()),reason='ENTRY_STATUS_UNKNOWN'))
    missing = {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION','MISSING_ADJUSTED_GAP'}
    for order in orders.to_dict('records'):
        symbol,day,reason = order['symbol'],order['date'],order['reason']
        check_day = day
        if reason == 'MISSING_PREVIOUS_SESSION':
            i = sessions.get_loc(pd.Timestamp(day)); check_day = str(sessions[i-1].date()) if i else ''
        proof = no_trade_fact(facts,anchor,symbol,check_day) if order['side']=='sell' else None
        if reason in missing:
            if proof and reason in {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'}:
                explained.append(dict(symbol=symbol,date=day,reason=reason,proof=proof))
            else:
                unknown.append(dict(symbol=symbol,date=day,reason=reason))
        if reason=='SUSPENDED_OR_UNKNOWN':
            frame = frames[symbol]
            state = frame.at[pd.Timestamp(day),'is_suspended'] if pd.Timestamp(day) in frame.index else None
            if pd.isna(state) and not proof:
                unknown.append(dict(symbol=symbol,date=day,reason='SUSPENSION_STATUS_UNKNOWN'))
    position = sum(replay.ledger.quantities(replay.ledger.physical_lots).values())
    pending = any(not c['active'] or not c['paid'] or c['remaining_qty'] or c['locked_tax']!=c['tax_paid'] for c in replay.ledger.claims)
    reasons = []
    if replay.interruption is not None: reasons.append('ACCOUNT_INTERRUPTED')
    if unknown: reasons.append('EXECUTION_INPUT_UNRESOLVED')
    if position: reasons.append('POSITION_UNSOLD_AT_TERMINAL_OR_SNAPSHOT')
    if pending: reasons.append('DIVIDEND_OR_TAX_NOT_SETTLED')
    complete = not reasons and equity.state.eq('KNOWN_DIAGNOSTIC').all()
    pnl = money(replay.ledger.cash-number('200000')) if complete else None
    result = dict(signal_date=anchor,model=model,slippage_bps=bps,
                  state='RESOLVED_DEFERRED_RESET_SLEEVE' if complete else 'UNRESOLVED_DEFERRED_RESET_SLEEVE',
                  net_pnl_cny=str(pnl) if pnl is not None else None,net_return=float(pnl/200000) if pnl is not None else None,
                  sleeve_positive=bool(pnl>0) if pnl is not None else None,reasons=reasons,
                  unknown_execution_inputs=unknown,known_suspension_explanations=explained,
                  end_date=str(replay.sessions[-1].date()),observed_sessions=len(replay.sessions),
                  extra_sessions_after_scheduled_H5=len(replay.sessions)-7,
                  terminal_reason=replay.terminal_reason or 'FROZEN_SNAPSHOT_REACHED_WITH_OPEN_STATE',
                  first_interruption=replay.interruption,end_cash_cny=str(replay.ledger.cash),
                  end_physical_shares=position,selected_count=len(replay.signals),fills=summary['actual_fills'],
                  future_entitlement_completeness_certified=False,actual_broker_reconciled=False)
    detail = dict(result=result,h5_state=replay.h5_state,equity=equity.to_dict('records'),
                  orders=orders.to_dict('records'),batches=batches.to_dict('records'),candidates=candidates.to_dict('records'),
                  simulated_journal=replay.ledger.receipts,claims=replay.ledger.claims,
                  physical_lots=replay.ledger.physical_lots,tax_lots=replay.ledger.tax_lots)
    return result,clean(detail)


def prefix_check(old,detail,h5):
    assert old['candidates']==detail['candidates']
    # A later interruption may add null-only DataFrame columns to earlier rows.
    for key in ['orders','equity']:
        before,after=old[key],[r for r in detail[key] if r['date']<=h5]
        assert len(before)==len(after),key
        for left,right in zip(before,after):
            left,right=dict(left),dict(right)
            for row in [left,right]:
                if row.get('stale_marks_json') is not None:
                    row['stale_marks_json']=sorted(json.loads(row['stale_marks_json']),key=lambda r:r['symbol'])
            assert all(left.get(k)==right.get(k) for k in left.keys()|right.keys()),(key,left,right)
    assert old['simulated_journal']==[r for r in detail['simulated_journal'] if r['date']<=h5]
    state = detail['h5_state']
    assert state['cash']==old['result']['end_cash_cny'] and state['claims']==old['claims']
    assert sum(l['quantity'] for l in state['physical_lots'])==old['result']['end_physical_shares']
    for before,after in zip(old['batches'],state['batches']):
        assert all(before[k]==v for k,v in after.items())
    assert len(old['batches'])==len(state['batches'])


def run(protocol):
    spec = read(ROOT/protocol)
    commit = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    if subprocess.check_output(['git','show',commit+':'+protocol],cwd=ROOT)!=(ROOT/protocol).read_bytes():
        raise ValueError('Register before execution')
    for p,digest in spec['frozen_sha256'].items():
        if sha(ROOT/p)!=digest: raise ValueError('Changed input: '+p)
    assert spec['models']==MODELS and spec['cost_scenarios_bps']==COSTS
    assert {n:version(n) for n in spec['versions']}==spec['versions']
    out,public = ROOT/spec['data_directory'],ROOT/spec['report_directory']
    if out.exists() or public.exists(): raise FileExistsError('Keep all prior attempts')
    out.mkdir(parents=True);public.mkdir(parents=True)
    started = time.monotonic();results=[];error=None;prefixes=0
    write_json(out/'started.json',dict(started_at=datetime.now(timezone.utc).isoformat(),registration_commit=commit))
    source = read(ROOT/spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT/source['calendar'],parse_dates=['date']).date)
    sessions = sessions[(sessions>=source['start'])&(sessions<=source['end'])]
    assert len(sessions)==3350
    scores = pd.read_parquet(ROOT/source['scores']); groups={d:g for d,g in scores.groupby('date')}
    catalog = pd.read_csv(ROOT/source['catalog']);factor=pd.read_csv(ROOT/source['factor_observations'])
    added=read(ROOT/source['added_events'])
    cash = read(ROOT/source['cash_events'])+[e for e in added if not e.get('literal_mixed_coefficients')]
    cash.append(cash_event(read(ROOT/source['new_cash_review'])))
    mixed = [e for e in added if e.get('literal_mixed_coefficients')]
    evidence = pd.read_csv(ROOT/spec['suspension_evidence']).fillna('')
    evidence = evidence[evidence.leg.eq('exit') & evidence.exit_evidence_origin.isin(['PRIMARY','SUPPLEMENT']) &
                        evidence.exit_scope.eq('AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')]
    facts = {key:g.to_dict('records') for key,g in evidence.groupby(['signal_date','symbol'])}
    frames = BoundedFrames()
    try:
        with gzip.open(ROOT/spec['v94_cases'],'rt') as prior, (out/'cases.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
            for i in range(0,len(sessions),5):
                anchor = sessions[i];picks=groups.get(anchor,scores.iloc[:0])
                symbols=set().union(*(set(picks.sort_values([m,'symbol'],ascending=[False,True]).head(20).symbol) for m in MODELS))
                cat=catalog[catalog.symbol.isin(symbols)]
                observations=factor[factor.symbol.isin(symbols)&factor.observed_date.ge(str(anchor.date()))].to_dict('records')
                ce=[e for e in cash if e['symbol'] in symbols and e['record_date']>=str(anchor.date())]
                me=[e for e in mixed if e['symbol'] in symbols and e['record_date']>=str(anchor.date())]
                for bps in COSTS:
                    for model in MODELS:
                        old=json.loads(next(prior))
                        assert (old['result']['signal_date'],old['result']['model'],old['result']['slippage_bps'])==(str(anchor.date()),model,bps)
                        if i+6>=len(sessions):
                            detail=old;result=old['result']
                        else:
                            result,detail=execute(sessions[i:],picks,model,bps,frames,cat,ce,me,observations,facts)
                            prefix_check(old,detail,str(sessions[i+6].date()));prefixes+=1
                        results.append(result)
                        stream.write((json.dumps(detail,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
                if i%125==0:
                    print(json.dumps(dict(cohorts=i//5+1,cases=len(results),prefixes=prefixes,seconds=time.monotonic()-started)),flush=True)
            assert next(prior,None) is None
    except Exception as exc:
        error=dict(type=type(exc).__name__,error=str(exc));raise
    finally:
        write_json(public/'case_results.json',clean(results))
        write_json(public/'summary.json',dict(phase='v95-deferred-physical-reset-sleeves',registration_commit=commit,
                   protocol_sha256=sha(ROOT/protocol),finished_at=datetime.now(timezone.utc).isoformat(),execution_error=error,
                   expected_cases=6030,case_records=len(results),h5_prefixes_exact=prefixes,
                   comparisons=common_comparisons(results) if len(results)==6030 else None,
                   elapsed_seconds=time.monotonic()-started,external_http_requests=0,new_model_fits=0,
                   old_account_replays_rerun=0,continuous_account=False,qualified_win_rate=None,whole_history_net_metrics=None,
                   output_sha256={str(p.relative_to(ROOT)):sha(p) for base in [out,public] for p in sorted(base.rglob('*')) if p.is_file()}))


if __name__=='__main__':
    def prohibited(*args,**kwargs): raise AssertionError('This experiment is offline')
    with patch.object(socket.socket,'connect',prohibited),patch.object(socket.socket,'connect_ex',prohibited),patch.object(socket,'getaddrinfo',prohibited):
        run(sys.argv[1])
