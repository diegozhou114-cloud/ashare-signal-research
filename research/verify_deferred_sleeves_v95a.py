"""Independent evidence/arithmetic audit; never import either new executor."""
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, time, timezone
from decimal import Decimal, ROUND_HALF_UP
import gzip
import json
from pathlib import Path
import sys

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_validation_v11 import entry_overlay


def read(path):
    return json.loads(Path(path).read_text())


def dec(value):
    return Decimal(str(value))


def cents(value):
    return value.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)


def equal_records(before,after):
    assert len(before)==len(after)
    for a,b in zip(before,after):
        a,b=dict(a),dict(b)
        for row in [a,b]:
            if row.get('stale_marks_json') is not None:
                row['stale_marks_json']=sorted(json.loads(row['stale_marks_json']),key=lambda x:x['symbol'])
        assert all(a.get(k)==b.get(k) for k in a.keys()|b.keys()),(a,b)


def suspension(facts,anchor,symbol,day):
    for row in facts.get((anchor,symbol),[]):
        if row['exit_evidence_origin'] not in ['PRIMARY','SUPPLEMENT'] or row['exit_scope']!='AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY':
            continue
        start,end,kind=row['exit_start_date'],row['exit_bound_date'],row['exit_bound_kind']
        if not start or not end or not start<=day<=end:
            continue
        if kind not in ['RESUMPTION_EXCLUSIVE','CONFIRMED_THROUGH_INCLUSIVE'] or day==end and kind=='RESUMPTION_EXCLUSIVE':
            continue
        if day==start:
            if row['exit_start_precision']!='OPEN' or row['exit_start_session_local'] not in ['','OPEN','MORNING_OPEN']:
                continue
            if row['exit_start_time_local']:
                try:clock=time.fromisoformat(row['exit_start_time_local'])
                except ValueError:continue
                if clock>time(9,15):continue
        return row
    return None


def verify(protocol):
    spec=read(ROOT/protocol);prior_spec=read(ROOT/spec['v94_protocol'])
    public=ROOT/spec['report_directory'];out=ROOT/spec['data_directory']
    if (public/'verification.json').exists():raise FileExistsError('Audit outputs are write-once')
    summary=read(public/'summary.json');results=read(public/'case_results.json')
    assert summary['execution_error'] is None and summary['case_records']==len(results)==6030
    assert summary['h5_prefixes_exact']==6021 and summary['protocol_sha256']==sha(ROOT/protocol)
    for name,digest in {**spec['frozen_sha256'],**summary['output_sha256']}.items():
        assert sha(ROOT/name)==digest,name
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT/prior_spec['calendar'],parse_dates=['date']).date)
    calendar=calendar[(calendar>=prior_spec['start'])&(calendar<=prior_spec['end'])]
    expected=[(str(calendar[i].date()),m,b) for i in range(0,len(calendar),5)
              for b in spec['cost_scenarios_bps'] for m in spec['models']]
    assert [(r['signal_date'],r['model'],r['slippage_bps']) for r in results]==expected
    scores=pd.read_parquet(ROOT/prior_spec['scores']);rankings={}
    for model in spec['models']:
        ordered=scores[scores[model].notna()].sort_values(['date',model,'symbol'],ascending=[True,False,True])
        rankings[model]={str(d.date()):g.head(20)[['symbol',model]].to_records(index=False).tolist() for d,g in ordered.groupby('date')}
    manifest=read(ROOT/'data_research/asr_v8/manifest.json')
    sources={r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    risk=read(ROOT/'research/asr_v10_reviewed_evidence.json')['exit_cases'];cache=OrderedDict()

    def bars(symbol):
        if symbol not in cache:
            record=sources[symbol];path=ROOT/'data_research/asr_v8'/record['file']
            assert sha(path)==record['sha256'],symbol
            cache[symbol]=entry_overlay(pd.read_parquet(path),symbol,risk).set_index('date').sort_index()
        cache.move_to_end(symbol)
        while len(cache)>96:cache.popitem(last=False)
        return cache[symbol]

    evidence=pd.read_csv(ROOT/spec['suspension_evidence']).fillna('')
    evidence=evidence[evidence.leg.eq('exit')]
    facts={key:g.to_dict('records') for key,g in evidence.groupby(['signal_date','symbol'])}
    events=read(ROOT/prior_spec['cash_events'])+read(ROOT/prior_spec['added_events'])
    events.append(read(ROOT/prior_spec['data_directory']/'new_cash_event.json'))
    event_by_id={e['event_id']:e for e in events}
    totals=Counter();delay_rows=[];gap_rows=[];year_rows=[]
    with gzip.open(ROOT/spec['v94_cases'],'rt') as old_stream,gzip.open(out/'cases.jsonl.gz','rt') as stream:
        for index,line in enumerate(stream):
            detail=json.loads(line);old=json.loads(next(old_stream));r=detail['result']
            assert r==results[index];anchor=r['signal_date'];model=r['model'];bps=r['slippage_bps']
            assert (anchor,model,bps)==expected[index]
            totals['cases']+=1;i=calendar.get_loc(pd.Timestamp(anchor))
            if i+6>=len(calendar):
                assert detail==old and r['net_return'] is None;totals['immature']+=1;continue
            totals['mature']+=1;h5=str(calendar[i+6].date());state=detail['h5_state']
            assert old['candidates']==detail['candidates']
            equal_records(old['orders'],[x for x in detail['orders'] if x['date']<=h5])
            equal_records(old['equity'],[x for x in detail['equity'] if x['date']<=h5])
            assert old['simulated_journal']==[x for x in detail['simulated_journal'] if x['date']<=h5]
            assert state['cash']==old['result']['end_cash_cny'] and state['claims']==old['claims']
            assert sum(x['quantity'] for x in state['physical_lots'])==old['result']['end_physical_shares']
            assert len(old['batches'])==len(state['batches'])
            for a,b in zip(old['batches'],state['batches']):assert all(a[k]==v for k,v in b.items())
            totals['h5_prefixes']+=1
            wanted=rankings[model].get(anchor,[])
            assert len(detail['candidates'])==len(wanted)==r['selected_count']
            for rank,(candidate,(symbol,score)) in enumerate(zip(detail['candidates'],wanted),1):
                assert (candidate['symbol'],candidate['rank'],candidate['score'])==(symbol,rank,score)
                assert candidate['entry_date']==str(calendar[i+1].date())
            days=calendar[i:i+r['observed_sessions']]
            assert [x['date'] for x in detail['equity']]==[str(d.date()) for d in days]
            assert r['end_date']==str(days[-1].date()) and r['extra_sessions_after_scheduled_H5']==len(days)-7>=0
            if r['first_interruption'] is not None:
                d=pd.Timestamp(r['first_interruption']['date'])
                assert days[-1]==max(calendar[i+6],d)
                assert r['terminal_reason']=='KNOWN_STATE_INTERRUPTED'
                assert all(x['date']<=str(d.date()) for x in detail['orders'])
            filled=[x for x in detail['orders'] if x['filled_qty']]
            assert len(filled)==r['fills'];capacity=defaultdict(Decimal)
            for order in filled:
                side,day,qty=order['side'],pd.Timestamp(order['date']),order['filled_qty']
                assert isinstance(qty,int) and qty>0
                assert day==calendar[i+1] if side=='buy' else day>=calendar[i+6]
                if side=='buy':assert qty%100==0
                frame=bars(order['symbol']);bar=frame.loc[day];prev=calendar[calendar.get_loc(day)-1]
                assert prev in frame.index and pd.notna(bar.is_suspended) and not bool(bar.is_suspended)
                raw=dec(bar.raw_open);assert raw>0
                assert dec(order['price'])==raw*(Decimal(1)+(1 if side=='buy' else -1)*dec(bps)/10000)
                if all(pd.notna(bar.get(k)) and bar[k]>0 for k in ['limit_up','limit_down','limit_reference']):
                    assert float(raw)<bar.limit_up-1e-8 if side=='buy' else float(raw)>bar.limit_down+1e-8
                assert bar.open>0 and frame.at[prev,'close']>0
                gap=bar.open/frame.at[prev,'close']-1
                threshold=(float(bar.limit_pct)-.002 if pd.notna(bar.get('limit_pct')) and bar.limit_pct>0
                           else (.048 if pd.isna(bar.get('is_st')) or bool(bar.is_st) else .098))
                assert gap<threshold if side=='buy' else gap>-threshold
                value=dec(order['price'])*qty;commission=max(Decimal(5),cents(value*Decimal('.0003')))
                transfer=cents(value*(Decimal('.00001') if day>=pd.Timestamp('2022-04-29') else Decimal('.00002')))
                stamp=cents(value*(Decimal('.0005') if day>=pd.Timestamp('2023-08-28') else Decimal('.001'))) if side=='sell' else Decimal(0)
                assert dec(order['fees'])==commission+transfer+stamp and dec(order['notional'])==cents(value)
                capacity[(day,order['symbol'])]+=raw*qty
                assert capacity[(day,order['symbol'])]<=dec(frame.at[prev,'amount'])*Decimal('.01')
                totals['fills_raw_fees_capacity_checked']+=1
                if day>calendar[i+6]:totals['fills_after_h5']+=1
            trade_rows=[x for x in detail['simulated_journal'] if x['kind'] in ['buy','sell']]
            assert [(x['date'],x['symbol'],x['kind'],x['quantity'],x['price'],x['fees']) for x in trade_rows]==[
                (x['date'],x['symbol'],x['side'],x['filled_qty'],x['price'],x['fees']) for x in filled]
            running=Decimal(200000);lots=defaultdict(list);trade_index=0
            for journal in detail['simulated_journal']:
                running+=dec(journal['cash_delta']);assert running>=0
                kind=journal['kind'];day=pd.Timestamp(journal['date'])
                if kind=='buy':
                    assert dec(journal['cash_delta'])==-cents(dec(journal['price'])*journal['quantity']+dec(journal['fees']))
                    lots[journal['symbol']].append(dict(q=journal['quantity'],tradable=calendar[calendar.get_loc(day)+1]))
                elif kind=='MIXED_SHARE_CREDIT':
                    event=event_by_id[journal['event_id']]
                    assert journal['date']==event['credit_date']
                    assert journal['quantity']==int((dec(event['bonus_per_share'])+dec(event['transfer_per_share']))*journal['original_qty'])
                    lots[journal['symbol']].append(dict(q=journal['quantity'],tradable=pd.Timestamp(event['first_trading_date'])))
                elif kind=='sell':
                    qty=journal['quantity'];position=sum(x['q'] for x in lots[journal['symbol']])
                    assert qty<=position and (qty%100==0 or qty==position)
                    assert dec(journal['cash_delta'])==cents(dec(journal['price'])*qty-dec(journal['fees']))
                    for lot in lots[journal['symbol']]:
                        if lot['tradable']>day:continue
                        take=min(qty,lot['q']);lot['q']-=take;qty-=take
                    assert qty==0,'T+1 or listed-credit clock'
                if kind in ['buy','sell']:
                    assert running==dec(filled[trade_index]['cash_after']);trade_index+=1
                if kind=='SIMULATED_TAX_DEBIT':assert journal['actual_broker_debit'] is False
            assert running==dec(r['end_cash_cny'])
            quantities={s:sum(x['q'] for x in group) for s,group in lots.items()}
            physical=Counter()
            for lot in detail['physical_lots']:physical[lot['symbol']]+=lot['quantity']
            assert {s:q for s,q in quantities.items() if q}=={s:q for s,q in physical.items() if q}
            assert sum(quantities.values())==r['end_physical_shares']
            unknown=[];explained=[]
            for candidate in detail['candidates']:
                symbol=candidate['symbol'];frame=bars(symbol);day=calendar[i+1]
                if day not in frame.index:unknown.append((symbol,str(day.date()),'ENTRY_BAR_MISSING'))
                elif any(pd.isna(frame.at[day,k]) for k in ['is_suspended','is_st','candidate_interval']):
                    unknown.append((symbol,str(day.date()),'ENTRY_STATUS_UNKNOWN'))
            for order in detail['orders']:
                symbol,day,reason=order['symbol'],order['date'],order['reason'];check=day
                if reason=='MISSING_PREVIOUS_SESSION':check=str(calendar[calendar.get_loc(pd.Timestamp(day))-1].date())
                proof=suspension(facts,anchor,symbol,check) if order['side']=='sell' else None
                if reason in ['MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION','MISSING_ADJUSTED_GAP']:
                    if proof and reason!='MISSING_ADJUSTED_GAP':explained.append((symbol,day,reason,proof))
                    else:unknown.append((symbol,day,reason))
                if reason=='SUSPENDED_OR_UNKNOWN':
                    frame=bars(symbol);value=frame.at[pd.Timestamp(day),'is_suspended'] if pd.Timestamp(day) in frame.index else None
                    if pd.isna(value) and not proof:unknown.append((symbol,day,'SUSPENSION_STATUS_UNKNOWN'))
            assert unknown==[(x['symbol'],x['date'],x['reason']) for x in r['unknown_execution_inputs']]
            assert len(explained)==len(r['known_suspension_explanations'])
            for (symbol,day,reason,fact),explanation in zip(explained,r['known_suspension_explanations']):
                assert (symbol,day,reason)==(explanation['symbol'],explanation['date'],explanation['reason'])
                p=explanation['proof']
                assert (p['origin'],p['start'],p['bound'],p['bound_kind'],p['claim_id'])==(
                    fact['exit_evidence_origin'],fact['exit_start_date'],fact['exit_bound_date'],fact['exit_bound_kind'],fact['exit_claim_id'])
            totals['suspension_explanations_checked']+=len(explained)
            pending=any(not c['active'] or not c['paid'] or c['remaining_qty'] or dec(c['locked_tax'])!=dec(c['tax_paid']) for c in detail['claims'])
            reasons=[]
            if r['first_interruption'] is not None:reasons.append('ACCOUNT_INTERRUPTED')
            if unknown:reasons.append('EXECUTION_INPUT_UNRESOLVED')
            if sum(quantities.values()):reasons.append('POSITION_UNSOLD_AT_TERMINAL_OR_SNAPSHOT')
            if pending:reasons.append('DIVIDEND_OR_TAX_NOT_SETTLED')
            assert r['reasons']==reasons
            for claim in detail['claims']:
                event=claim['event'];original=event_by_id[event['event_id']]
                for field in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share','primary_sha256']:
                    assert event[field]==original[field]
                payments=[x for x in detail['simulated_journal'] if x['kind']=='cash_dividend' and x['event_id']==event['event_id']]
                assert bool(payments)==claim['paid']
                if payments:
                    assert sum((dec(x['cash_delta']) for x in payments),Decimal(0))==dec(claim['net_cash'])
                    assert all(x['date']>=event['pay_date'] for x in payments)
                debits=[x for x in detail['simulated_journal'] if x['kind']=='SIMULATED_TAX_DEBIT' and x['event_id']==event['event_id']]
                assert -sum((dec(x['cash_delta']) for x in debits),Decimal(0))==dec(claim['tax_paid'])
            resolved=not reasons and all(x['state']=='KNOWN_DIAGNOSTIC' for x in detail['equity'])
            if resolved:
                assert r['state']=='RESOLVED_DEFERRED_RESET_SLEEVE'
                pnl=running-Decimal(200000)
                assert dec(r['net_pnl_cny'])==pnl and abs(r['net_return']-float(pnl/200000))<1e-15
                assert r['sleeve_positive']==(pnl>0)
                assert sum((dec(b['net_pnl_cny']) for b in detail['batches']),Decimal(0))==pnl
                assert r['terminal_reason']=='PHYSICAL_POSITION_AND_KNOWN_CLAIMS_SETTLED'
                totals['resolved']+=1
                if old['result']['net_return'] is None:totals['newly_resolved']+=1
            else:
                assert r['net_return'] is None and r['net_pnl_cny'] is None and r['sleeve_positive'] is None
                totals['unresolved_mature']+=1
            if old['result']['net_return'] is not None:
                assert r['net_return']==old['result']['net_return'] and r['net_pnl_cny']==old['result']['net_pnl_cny']
            delay_rows.append(dict(signal_date=anchor,model=model,slippage_bps=bps,end_date=r['end_date'],
                extra_sessions=r['extra_sessions_after_scheduled_H5'],resolved=resolved,
                newly_resolved=resolved and old['result']['net_return'] is None,terminal_reason=r['terminal_reason']))
            for symbol,day,reason in unknown:
                gap_rows.append(dict(signal_date=anchor,model=model,slippage_bps=bps,stage='SOURCE_INPUT',date=day,symbol=symbol,reason=reason))
            if r['first_interruption'] is not None:
                interruption=r['first_interruption'];gap_rows.append(dict(signal_date=anchor,model=model,slippage_bps=bps,
                    stage='ACCOUNT_INTERRUPTION',date=interruption['date'],symbol=interruption.get('symbol',''),reason=interruption['reason']))
            for symbol,qty in quantities.items():
                if qty:gap_rows.append(dict(signal_date=anchor,model=model,slippage_bps=bps,stage='UNSOLD_POSITION',date=r['end_date'],symbol=symbol,reason='POSITION_RETAINED',quantity=qty))
            if pending:gap_rows.append(dict(signal_date=anchor,model=model,slippage_bps=bps,stage='UNSETTLED_RIGHT_OR_TAX',date=r['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
            if index%450==0:print(dict(cases=index+1,verified_prefixes=totals['h5_prefixes']),flush=True)
        assert next(old_stream,None) is None
    assert totals['cases']==6030 and totals['mature']==totals['h5_prefixes']==6021 and totals['immature']==9
    frame=pd.DataFrame(results)
    for report in summary['comparisons']:
        panel=frame[frame.slippage_bps.eq(report['slippage_bps'])].pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models'])
        common=panel.dropna();assert report['scheduled_cohorts']==670 and report['common_resolved_cohorts']==len(common)
        for model in spec['models']:
            assert abs(report['conditional_mean_net_returns'][model]-float(common[model].mean()))<1e-15
            assert report['conditional_positive_sleeve_frequencies'][model]==float(common[model].gt(0).mean())
        for key,value in report['conditional_mean_paired_differences'].items():
            a,b=key.split('__minus__');assert abs(value-float((common[a]-common[b]).mean()))<1e-15
        for year,group in panel.groupby(panel.index.str[:4]):
            complete=group.dropna();year_rows.append(dict(year=year,slippage_bps=report['slippage_bps'],
                scheduled=len(group),common_resolved=len(complete),unresolved_or_immature=len(group)-len(complete)))
        assert report['qualified_win_rate'] is None and report['full_period_mean_net_returns'] is None
    pd.DataFrame(delay_rows).to_csv(public/'delay_distribution.csv',index=False)
    pd.DataFrame(year_rows).to_csv(public/'coverage_by_year.csv',index=False)
    pd.DataFrame(gap_rows).sort_values(['date','signal_date','symbol','stage','model','slippage_bps']).to_csv(public/'ordered_gap_queue.csv',index=False)
    audit=dict(status='PASS_ALL_H5_PREFIXES_RETAINED_POSITIONS_DELAYED_FILLS_CASH_AND_MISSINGNESS',
        verified_at=datetime.now(timezone.utc).isoformat(),totals=dict(totals),
        auditor_sha256=sha(Path(__file__)),protocol_sha256=sha(ROOT/protocol),summary_sha256=sha(public/'summary.json'),
        imports_new_executor=False,new_simulations=0,external_http_requests=0,
        audit_scope='Independent arithmetic, original-source fills/capacity/T+1, sealed H5 prefix, known-claim journal, pause intervals and missingness. Not new legal/broker/ST/PIT certification.',
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={p.name:sha(p) for p in [public/'delay_distribution.csv',public/'coverage_by_year.csv',public/'ordered_gap_queue.csv']})
    write_json(public/'verification.json',audit);print(json.dumps(audit,ensure_ascii=False))


if __name__=='__main__':verify(sys.argv[1])
