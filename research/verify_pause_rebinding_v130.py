"""Independent latest6030 no-sale, source, unchanged-economics and null audit."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

from verify_inherited_pauses_v96a import sources
from check_economics_v129 import check_economics
from verify_record_replay_v127 import check_snapshots

ROOT = Path(__file__).resolve().parents[1]


def read(path): return json.loads((ROOT/path).read_text())
def sha(path): return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def key(row): return tuple(row[k] for k in ('signal_date','model','slippage_bps'))


def write(path,value):
    with path.open('x') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')


def explanation(u,detail,facts,previous):
    if u['reason'] not in ('MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'): return None
    orders=[o for o in detail['orders'] if (o['symbol'],o['date'],o['side'],o['reason'])==(u['symbol'],u['date'],'sell',u['reason'])]
    if len(orders)!=1: return None
    order=orders[0]
    if order['status']!='BLOCKED' or order['filled_qty']!=0 or any(order.get(k) is not None for k in ('price','notional','fees','cash_after')): return None
    day=previous[u['date']] if u['reason']=='MISSING_PREVIOUS_SESSION' else u['date']
    hits=[]
    for f in facts:
        if f['symbol']!=u['symbol']: continue
        if day<f['start_date'] or day==f['start_date'] and f['start_precision']!='OPEN': continue
        if day>f['end_date'] or day==f['end_date'] and f['end_kind']=='RESUMPTION_EXCLUSIVE': continue
        hits.append(f)
    assert len(hits)<=1
    if not hits: return None
    return dict(**u,checked_suspended_date=day,fact_id=hits[0]['fact_id'],claim='REVIEWED_NO_SALE_ONLY_NO_FILL_OR_QUOTE_CREATED')


def check_case(detail,parent,record,facts,previous):
    assert record['execution_replayed'] is False and record['original_economic_trace_unchanged'] is True
    old=parent['result'];expected=deepcopy(old);proofs=[]
    if old['state']!='IMMATURE_H5_AT_FROZEN_END':
        remaining=[]
        for u in old.get('unknown_execution_inputs',[]):
            proof=explanation(u,detail,facts,previous)
            if proof: proofs.append(proof)
            else: remaining.append(u)
        expected['unknown_execution_inputs']=remaining
        if not remaining: expected['reasons']=[r for r in old['reasons'] if r!='EXECUTION_INPUT_UNRESOLVED']
        if not expected['reasons'] and all(e['state']=='KNOWN_DIAGNOSTIC' for e in detail['equity']) and old['net_return'] is None:
            assert old['first_interruption'] is None and old['end_physical_shares']==0
            assert not any(l['quantity'] for l in detail['physical_lots'])
            assert all(c['active'] and c['paid'] and not c['remaining_qty'] and D(c['locked_tax'])==D(c['tax_paid']) for c in detail['claims'])
            cash=D(200000)+sum((D(j['cash_delta']) for j in detail['simulated_journal']),D(0))
            assert cash==D(old['end_cash_cny'])==D(detail['equity'][-1]['cash'])
            pnl=cash-200000
            assert sum((D(b['net_pnl_cny']) for b in detail['batches']),D(0))==pnl
            expected.update(state='RESOLVED_V130_REBOUND_AUDITED_NO_SALE',net_pnl_cny=str(pnl),net_return=float(pnl/200000),sleeve_positive=pnl>0)
    assert record['new_no_sale_explanations']==proofs
    assert record['result']==expected
    if old['net_return'] is not None: assert record['result']==old
    return proofs


def run(protocol):
    audit=read(protocol);spec=read(audit['classification_protocol'])
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for p,h in {**spec['frozen_sha256'],**audit['frozen_sha256']}.items(): assert sha(p)==h,p
    summary=read(spec['report_directory']+'/summary.json')
    assert summary['protocol_sha256']==sha(audit['classification_protocol'])
    for p,h in summary['output_sha256'].items(): assert sha(p)==h,p
    facts=read(spec['bindings'])['facts'];source_totals=sources(facts)
    assert len(facts)==9 and source_totals==dict(source_documents=18,source_pages=19,quote_spans=20)==summary['source_totals']
    assert read(spec['source_audit'])['status']=='PASS_ORIGINAL_SOURCES_AND_ALL_SEALED_ECONOMIC_TRACES'
    cal=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    previous=dict(zip(cal[1:].strftime('%Y-%m-%d'),cal[:-1].strftime('%Y-%m-%d')))
    replacements={}
    for src in spec['economic_sources'][1:]:
        with gzip.open(ROOT/src['path'],'rt') as stream:
            for line in stream:
                row=json.loads(line);replacements[key(row['result'])]=(row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),src['kind'])
    all_records=[];results=[];changed=[];gaps=[];all_proofs=[];scope=[];counts=Counter();kinds=Counter();newly=[]
    with gzip.open(ROOT/spec['economic_sources'][0]['path'],'rt') as base,gzip.open(ROOT/spec['parent_classifications'],'rt') as parents,gzip.open(ROOT/spec['data_directory']/'classifications.jsonl.gz','rt') as classified:
        for line,parent_line,new_line in zip(base,parents,classified,strict=True):
            original,parent,record=json.loads(line),json.loads(parent_line),json.loads(new_line)
            k=key(parent['result']);assert key(original['result'])==key(record['result'])==k
            detail,digest,kind=replacements.get(k,(original,hashlib.sha256(line.encode()).hexdigest(),'v95a'))
            assert record['parent_classification_line_sha256']==hashlib.sha256(parent_line.encode()).hexdigest()
            assert record['economic_source_kind']==parent['economic_source_kind']==kind
            assert record['economic_case_line_sha256']==parent['economic_case_line_sha256']==digest
            proofs=check_case(detail,parent,record,facts,previous)
            r=record['result'];counts['prior_resolved']+=parent['result']['net_return'] is not None
            if r!=parent['result']:
                changed.append((detail,parent,record));counts['changed_results']+=1
            if r['net_return'] is not None and parent['result']['net_return'] is None: newly.append({f:r[f] for f in ('signal_date','model','slippage_bps')})
            counts['explained_inputs']+=len(proofs);kinds[kind]+=1
            ident=dict(signal_date=k[0],model=k[1],slippage_bps=k[2])
            for p in proofs:
                all_proofs.append(dict(**ident,**p));scope.append(dict(**ident,**{f:p[f] for f in ('symbol','date','reason','checked_suspended_date','fact_id')}))
            gaps.extend(dict(**ident,stage='SOURCE_INPUT',**u) for u in r.get('unknown_execution_inputs',[]))
            stop=r.get('first_interruption')
            if stop:gaps.append(dict(**ident,stage='ACCOUNT_INTERRUPTION',date=stop['date'],symbol=stop.get('symbol',''),reason=stop['reason']))
            for lot in detail.get('physical_lots',[]):
                if lot['quantity']:gaps.append(dict(**ident,stage='UNSOLD_POSITION',date=r['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or D(c['locked_tax'])!=D(c['tax_paid']) for c in detail.get('claims',[])):
                gaps.append(dict(**ident,stage='UNSETTLED_RIGHT_OR_TAX',date=r['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
            results.append(r);all_records.append(record)
    assert len(results)==6030 and results==read(spec['report_directory']+'/case_results.json')
    rebuilt=dict(scanned_cases=len(results),matching_unknown_inputs=scope,
        affected_cases=len({(r['signal_date'],r['model'],r['slippage_bps']) for r in scope}),affected_anchors=sorted({r['signal_date'] for r in scope}))
    assert rebuilt==read(spec['census'])
    pd.testing.assert_frame_equal(pd.read_csv(ROOT/spec['report_directory']/'new_no_sale_explanations.csv'),pd.DataFrame(all_proofs),check_dtype=False)
    assert counts['prior_resolved']==summary['prior_resolved_preserved']==read(spec['parent_audit'])['totals']['resolved']
    assert counts['changed_results']==summary['changed_results'] and counts['explained_inputs']==summary['explained_unknown_inputs']
    assert newly==summary['newly_resolved_cases']
    frame=pd.DataFrame(results)
    for comp in summary['comparisons']:
        bps=comp['slippage_bps'];values=frame[frame.slippage_bps.eq(bps)].pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models']);common=values.dropna()
        assert len(values)==comp['scheduled_cohorts'] and len(common)==comp['common_resolved_cohorts']
        assert comp['unresolved_or_immature_cohorts']==len(values)-len(common)
        for m in spec['models']:
            assert abs(float(common[m].mean())-comp['conditional_mean_net_returns'][m])<1e-15
            assert float(common[m].gt(0).mean())==comp['conditional_positive_sleeve_frequencies'][m]
        for a,b in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]:
            assert abs(float((common[a]-common[b]).mean())-comp['conditional_mean_paired_differences'][a+'__minus__'+b])<1e-15
        assert comp['complete_case_means_are_conditional_not_full_period'] is True
        assert comp['qualified_win_rate'] is comp['statistical_significance'] is comp['full_period_mean_net_returns'] is comp['continuous_account_return'] is None
    for k in ('account_replays','new_fills','new_quotes','new_model_fits','new_http_requests','new_unseen_return_samples'):assert summary[k]==0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_promoted'] is summary['actual_broker_reconciled'] is summary['continuous_account'] is False
    manifest=read('data_research/asr_v8/manifest.json');bars={r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    symbols={c['symbol'] for detail,parent,r in changed for c in detail['candidates']};frames={}
    for symbol in symbols:
        info=bars[symbol];p='data_research/asr_v8/'+info['file'];assert sha(p)==info['sha256']
        frames[symbol]=pd.read_parquet(ROOT/p).set_index('date').sort_index()
    rights={e['event_id']:e for path in audit['rights_terms_audits'] for e in read(path)['accepted_events']};assert len(rights)==6
    for detail,parent,record in changed:
        check_economics(dict(replay_detail=detail,result=record['result']),frames,rights,cal);check_snapshots(detail,frames)
    controls=[]
    detail,parent,record=deepcopy(changed[0])
    for mutation in ('fake_return','fake_proof','fake_state','broker_upgrade','fake_replay'):
        altered=deepcopy(record)
        if mutation=='fake_return':altered['result']['net_return']=float(D(str(record['result']['net_return']))+D('.001'))
        elif mutation=='fake_proof':altered['new_no_sale_explanations'][0]['fact_id']='fake'
        elif mutation=='fake_state':altered['result']['state']='IMMATURE_H5_AT_FROZEN_END'
        elif mutation=='broker_upgrade':altered['result']['actual_broker_reconciled']=True
        else:altered['execution_replayed']=True
        assert altered!=record
        try:check_case(detail,parent,altered,facts,previous)
        except (AssertionError,KeyError,ValueError):controls.append(mutation);continue
        raise AssertionError('Accepted mutation '+mutation)
    u=parent['result']['unknown_execution_inputs'][0];matched=explanation(u,detail,facts,previous);assert matched
    for mutation in ('buy_not_exempt','filled_sell_not_exempt','priced_order_not_exempt','duplicate_order_not_exempt','outside_interval_not_exempt'):
        altered=deepcopy(detail);orders=[o for o in altered['orders'] if (o['symbol'],o['date'],o['side'],o['reason'])==(u['symbol'],u['date'],'sell',u['reason'])];assert len(orders)==1
        if mutation=='buy_not_exempt':orders[0]['side']='buy'
        elif mutation=='filled_sell_not_exempt':orders[0]['filled_qty']=100
        elif mutation=='priced_order_not_exempt':orders[0]['price']='1'
        elif mutation=='duplicate_order_not_exempt':altered['orders'].append(deepcopy(orders[0]))
        else:
            # A missing current quote on the resumption date is outside the
            # exclusive suspension boundary; a missing PREVIOUS quote differs.
            f=next(f for f in facts if f['fact_id']==matched['fact_id']);changed_u=dict(u,date=f['end_date'])
            orders[0]['date']=changed_u['date'];assert explanation(changed_u,altered,facts,previous) is None
            controls.append(mutation);continue
        assert altered!=detail and explanation(u,altered,facts,previous) is None;controls.append(mutation)
    for mutation in ('cash','share_quantity','claim_tax'):
        altered=deepcopy(detail);r=deepcopy(record['result'])
        if mutation=='cash':r['end_cash_cny']=str(D(r['end_cash_cny'])+D('.01'))
        elif mutation=='share_quantity':next(j for j in altered['simulated_journal'] if j['kind']=='buy')['quantity']+=1
        else:altered['claims'][0]['tax_paid']=str(D(altered['claims'][0]['tax_paid'])+D('.01'))
        assert altered!=detail or r!=record['result']
        try:check_economics(dict(replay_detail=altered,result=r),frames,rights,cal)
        except (AssertionError,KeyError,ValueError):controls.append(mutation);continue
        raise AssertionError('Accepted economic mutation '+mutation)
    totals=Counter('immature' if r['state']=='IMMATURE_H5_AT_FROZEN_END' else 'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved']==summary['resolved_cases']
    public=ROOT/audit['report_directory'];public.mkdir(parents=True,exist_ok=False)
    table=pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps']);table.to_csv(public/'ordered_gap_queue.csv',index=False,mode='x')
    primary=table[table.slippage_bps.eq(10)];queues={}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part=primary[primary.stage.eq(stage)]
        grouped=part.groupby(['date','symbol','reason']).agg(affected_case_rows=('model','size'),signal_dates=('signal_date',lambda x:'|'.join(sorted(set(x)))),models=('model',lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(public/name,index=False,mode='x');queues[stage]=dict(primary_rows=len(part),unique_date_symbol_reason=len(grouped))
    report=dict(status='PASS_V130_REBOUND_SOURCES_UNCHANGED_ECONOMICS_ALL6030',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),auditor_sha256=sha(__file__),imports_classifier_or_executor=False,
        all_cases_census_verified=6030,source_totals=source_totals,changed_classifications=len(changed),
        explained_unknown_inputs=counts['explained_inputs'],prior_resolved_preserved=counts['prior_resolved'],
        newly_resolved_cases=newly,totals=dict(totals),economic_source_case_counts=dict(kinds),
        primary_gap_stage_counts=primary.stage.value_counts().to_dict(),primary_queues=queues,
        negative_controls_rejected=controls,account_replays=0,new_fills=0,new_quotes=0,new_model_fits=0,new_http_requests=0,new_unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in public.iterdir() if p.is_file()})
    write(public/'verification.json',report)
    print({k:v for k,v in report.items() if k!='output_sha256'})


if __name__=='__main__':
    def offline(*args,**kwargs):raise AssertionError('Audit is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):run(sys.argv[1])
