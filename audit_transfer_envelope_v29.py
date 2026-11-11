"""Independent CSV/Decimal reconstruction; no production calculation imports."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR, ROUND_CEILING
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import time

import pandas as pd
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v29'
D=Decimal


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT/path).read_text())


def cents(value):
    return D(str(value)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def original_component(source, frames):
    batches, raw=frames[source['account']]
    groups=[];end=''
    for b in sorted(batches[batches.symbol.eq(source['symbol'])].to_dict('records'),key=lambda b:(b['entry_date'],int(b['batch_id']))):
        if not groups or b['entry_date']>end:
            groups.append([]);end=''
        groups[-1].append(b);end=max(end,b['exit_date'] or '2026-10-23')
    component=next(g for g in groups if source['batch_id'] in [int(b['batch_id']) for b in g])
    assert [int(b['batch_id']) for b in component]==source['batch_ids']
    expected=[];residuals=[]
    for b in component:
        assert b['closed']=='True'
        rows=[(i,r) for i,r in enumerate(raw.to_dict('records')) if r['batch_id'] and D(r['batch_id'])==D(b['batch_id']) and D(r['filled_qty'])>0]
        assert len(rows)==2 and [r['side'] for _,r in rows]==['buy','sell']
        q=int(D(rows[0][1]['filled_qty']));assert q>0 and q%100==0
        assert (rows[0][1]['date'],rows[1][1]['date'])==(b['entry_date'],b['exit_date'])
        for i,r in rows:
            assert r['status']=='filled' and D(r['requested_qty'])==D(r['filled_qty'])
            o=next(o for o in source['orders'] if o['source_order_row']==i)
            assert (o['date'],o['symbol'],o['side'],o['batch_id'],o['quantity'])==(r['date'],r['symbol'],r['side'],int(b['batch_id']),q)
            for field in ['filled_qty','requested_qty','raw_price','execution_price','notional','commission','transfer_fee','stamp_tax']:
                err=abs(D(r[field])-D(o['original_'+field]))
                assert err<=(D('1e-10') if field.endswith('_qty') else D('1e-9')),(field,err)
                residuals.append(err)
            expected.append(o)
    assert sorted(expected,key=lambda o:o['source_order_row'])==source['orders']
    return max(residuals,default=D(0))


def branches(source, policy):
    q=D(str(source['original_quantity']))*D(source['frozen_event']['transfer_per_share'])
    a=[('EXACT',int(q))] if q==int(q) else [('FLOOR',int(q.to_integral_value(rounding=ROUND_FLOOR))),('CEIL',int(q.to_integral_value(rounding=ROUND_CEILING)))]
    t=['MODERN_NATURAL_PERIOD'] if source['record_date']>'2015-09-08' else ['ANNOUNCED_LITERAL','RATE_DERIVED']
    return [dict(allocation=k,added_quantity=n,tax_basis=tax,fee_multiplier=m) for k,n in a for tax in t for m in policy['broker_fee_multipliers']]


def independent_case(result, source, spec, bars, calendar, catalog, frames, interval, status, missing):
    metadata_residual=original_component(source,frames)
    assert result['original_orders']==source['orders']
    event=result['source_event'];assert event==source['frozen_event']
    assert result['symbol']==source['symbol']=='sh601599' and result['batch_id']==source['batch_id']
    assert result['account']==source['account'] and result['status']=='PASS_CONDITIONAL_TRANSFER_RESEARCH_SCENARIO'
    policy=spec['scenarios']['fee_policy'];branch={k:result[k] for k in ['allocation','added_quantity','tax_basis','fee_multiplier']}
    assert branch in branches(source,policy)
    assert branch['allocation']=='EXACT' and branch['tax_basis']=='MODERN_NATURAL_PERIOD'
    assert result['fee_policy']==policy
    assert event['cash_per_share']=='.1' and event['bonus_per_share']=='0' and event['transfer_per_share']=='1'
    assert event['tax_conflict'] is False and event['credit_date'] is None
    buy,sell=source['orders'];q=buy['quantity'];added=q
    assert branch['added_quantity']==q==source['original_quantity'] and sell['quantity']==q
    record,ex,pay=event['record_date'],event['ex_date'],event['pay_date']
    assert (event['announcement_date'],record,ex,pay,event['first_trading_date'])==('2016-06-02','2016-06-07','2016-06-08','2016-06-08','2016-06-13')
    assert buy['date']<=record<ex<=sell['date']
    availability=event['first_trading_date'];assert availability<sell['date'] and result['share_available_after_close']==availability
    assert result['exact_credit_date_verified'] is False and result['new_share_tax_acquisition_date'] is None and result['new_share_tax_age_used'] is False
    selected=[]
    for r in catalog[catalog.symbol.eq(source['symbol'])].to_dict('records'):
        held=buy['date']<=r['record_date']<sell['date'] if r['record_date'] else buy['date']<r['ex_date']<=sell['date']
        if held:selected.append((r['symbol'],r['ex_date']))
    assert selected==[(source['symbol'],ex)]
    sessions=[d for d in calendar if buy['date']<=d<=max(sell['date'],pay)]
    assert sessions==source['sessions']==[s['date'] for s in result['snapshots']]
    actual=json.loads(json.dumps(source['orders']));actual[1]['quantity']+=added
    assert result['execution_orders']==actual
    cash_component=dict(event,event_id=event['event_id']+'__cash_component',transfer_per_share='0',bonus_per_share='0')
    assert result['cash_component']==cash_component
    gross=cents(q*D(event['cash_per_share']));cash=D(spec['research_capital_cny'])
    physical=0;tax=0;credited=False;paid=False;previous=anchor=anchor_price=None;adjustments=[]
    receipts=[];fees=[];snapshots=[];seen_missing=[];maximum=D(0)
    def receipt(day,kind,delta=0,**fields):
        receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(delta)),**fields))
    def rate(day):
        acquired=pd.Timestamp(buy['date']);d=pd.Timestamp(day)
        assert d>=acquired
        return D('.20') if d<=acquired+pd.DateOffset(months=1) else D('.10') if d<=acquired+pd.DateOffset(years=1) else D(0)
    for day in sessions:
        active=day>=ex
        if day==ex:receipt(day,'dividend_receivable',event_id=cash_component['event_id'],gross=str(gross))
        opening=physical
        for o in actual:
            if o['date']!=day:continue
            b=bars.loc[day];assert b.source_row_valid==True and b.is_suspended==False and b.is_st==False
            assert status[day]['tradestatus']=='1' and not interval['start_date']<=day<interval['resume_date']
            assert D(str(b.raw_open))==D(o['original_raw_price'])>0
            sign=1 if o['side']=='buy' else -1;n=o['quantity']
            price=D(str(b.raw_open))*(1+sign*D(str(source['slippage_bps']))/10000)
            notional=cents(n*price)
            commission=cents(max(D(policy['minimum_commission_cny']),notional*D(policy['commission_rate']))*D(branch['fee_multiplier']))
            transfer=cents(notional*D(policy['transfer_notional_rate'])*D(branch['fee_multiplier']))
            stamp=cents(notional*D(policy['sell_stamp_rate'])) if sign<0 else D('0.00')
            fee=commission+transfer+stamp
            delta=-cents(n*price+fee) if sign>0 else cents(n*price-fee)
            if sign>0:assert -delta<=cash
            else:assert credited and physical==q+added and day>availability and day>buy['date']
            cash+=delta;physical+=sign*n;tax+=sign*n
            assert cash>=0 and physical>=0
            receipt(day,o['side'],delta,symbol=source['symbol'],quantity=n,price=str(price),fees=str(fee))
            fees.append(dict(date=day,side=o['side'],quantity=n,price=str(price),notional=str(notional),commission=str(commission),transfer_fee=str(transfer),stamp_tax=str(stamp),total=str(fee)))
        if physical!=opening:receipt(day,'daily_net_tax_position',symbol=source['symbol'],net_quantity=physical-opening)
        if day==pay:
            cash+=gross;paid=True
            receipt(day,'cash_dividend',gross,event_id=cash_component['event_id'],scheduled_date=pay,credit_timing='conservative_session_close')
        if day==availability:
            assert physical==q
            physical+=added;tax+=added;credited=True
            receipt(day,'conditional_transfer_close',symbol=source['symbol'],quantity=added,availability_is_research_assumption=True,exact_credit_date_verified=False,new_share_tax_acquisition_date=None)
        # Rebuild from raw observed dates and frozen status, without using the saved trace.
        flag=status[day]['tradestatus'];suspended=interval['start_date']<=day<interval['resume_date']
        if day in bars.index:
            b=bars.loc[day]
            assert not suspended and flag=='1' and b.source_row_valid==True and b.is_suspended==False
            previous=D(str(b.raw_close));assert previous>0
            anchor=day;anchor_price=previous;adjustments=[];observed=str(previous)
        else:
            assert suspended and flag=='0' and day in missing and previous is not None
            seen_missing.append(day);observed=None
            if day==ex:
                assert event['announcement_date']<=day
                previous=(previous-D(event['cash_per_share']))/(1+D(event['bonus_per_share'])+D(event['transfer_per_share']))
                adjustments.append(event['event_id'])
        mark=dict(date=day,observed_raw_close=observed,reference_price=str(previous),is_theoretical=observed is None,
            reference_not_executable=True,fair_value_certified=False,official_historical_reference_verified=False,
            anchor_date=anchor,anchor_raw_close=str(anchor_price),applied_event_ids=list(adjustments),
            hypothetical_cent_tick_price=str(cents(previous)),hypothetical_tick_minus_reference=str(cents(previous)-previous))
        claim=added if active and not credited else 0
        reserve=cents(q*D(event['cash_per_share'])*rate(day if day<sell['date'] else sell['date'])) if active else D(0)
        pending=gross if active and not paid else D(0)
        ref_stock=cents(physical*previous);ref_claim=cents(claim*previous)
        stock=None if physical and observed is None else cents(physical*D(observed)) if physical else cents(0)
        claim_value=None if claim and observed is None else cents(claim*D(observed)) if claim else cents(0)
        nav=None if stock is None or claim_value is None else cents(cash+stock+claim_value+pending-reserve)
        expected=dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-reserve)),physical_shares={source['symbol']:physical},
            tax_shares={source['symbol']:tax},share_receivable_quantity=claim,share_receivable_spendable=False,
            stock_value=None if stock is None else str(stock),share_receivable_value_cny=None if claim_value is None else str(claim_value),
            dividend_receivable=str(pending),dividend_tax_reserve=str(reserve),locked_tax=str(reserve if day>=sell['date'] else D(0)),
            nav_cny=None if nav is None else str(nav),reference_stock_value_cny=str(ref_stock),reference_share_receivable_value_cny=str(ref_claim),
            reference_nav_cny=str(cents(cash+ref_stock+ref_claim+pending-reserve)),reference_mark=mark,reference_mark_enables_execution=False,
            reference_mark_in_available_cash=False,new_share_tax_acquisition_date=None,new_share_tax_age_certified=False,
            actual_broker_tax_debits_verified=False,theoretical_held_mark=bool(observed is None and (physical or claim)),real_brokerage_reconciliation=False)
        snapshots.append(expected)
    assert seen_missing==missing
    assert receipts==result['receipts'] and fees==result['fees']
    assert snapshots==result['snapshots']
    assert result['final_snapshot']==snapshots[-1]
    final=snapshots[-1]
    pnl=cents(D(final['nav_cny'])-D(spec['research_capital_cny']))
    assert pnl==D(result['economic_pnl_cny'])
    assert D(spec['research_capital_cny'])+sum((D(r['cash_delta']) for r in receipts),D(0))==cash
    assert physical==tax==0 and paid and credited
    assert result['final_tax_lots']==[dict(id=0,symbol=source['symbol'],acquired=buy['date'],quantity=0),dict(id=1,symbol=source['symbol'],acquired=None,quantity=0)]
    disposal=dict(event_id=cash_component['event_id'],acquired=buy['date'],disposal=sell['date'],quantity=q,tier='MEDIUM',
        supplement_rate=str(rate(sell['date'])),tax_reserve_locked_cny=str(cents(q*D(event['cash_per_share'])*rate(sell['date']))),actual_broker_debit=False)
    assert result['tax_disposals']==[disposal]
    for key in ['full_strategy_replay_qualified','real_brokerage_reconciliation','historical_fee_verified','account_allocation_verified','complete_event_coverage']:
        assert result[key] is False
    assert result['qualified_win_rate'] is None
    return dict(snapshots=len(snapshots),receipts=len(receipts),arithmetic_error_cny=str(maximum),metadata_max_residual=str(metadata_residual))


def run():
    spec=load('research/asr_v29_transfer_envelope.json');contract=load('research/asr_v29_result_contract.json')
    assert (ROOT/'research/asr_v29_transfer_envelope.json').read_bytes()==subprocess.check_output(['git','show','f83b202:research/asr_v29_transfer_envelope.json'],cwd=ROOT)
    assert (ROOT/'research/asr_v29_result_contract.json').read_bytes()==subprocess.check_output(['git','show','a0d0386:research/asr_v29_result_contract.json'],cwd=ROOT)
    for group in [spec['frozen_sha256'],contract['files_sha256']]:
        for file,digest in group.items():assert sha(ROOT/file)==digest,file
    policy=spec['scenarios']['fee_policy']
    assert [policy[k] for k in ['commission_rate','minimum_commission_cny','transfer_notional_rate','sell_stamp_rate']]==['0.0003','5','0.00001','0.001']
    pack=load('reports_v3/asr_v29/visual_pack.json');review=load('reports_v3/asr_v29/source_review.json');page_count=0
    for item in pack:
        assert sha(ROOT/item['source']['file'])==item['source']['sha256']
        assert item['all_pages_visually_reviewed'] is True
        pages=PdfReader(ROOT/item['source']['file']).pages
        assert item['visual_reviewed_pages']==list(range(1,len(pages)+1))
        for p,raw in zip(item['pages'],pages):
            assert ''.join(p['text'].split())==''.join(raw.extract_text().split())
            assert sha(ROOT/p['image_file'])==p['image_sha256'];page_count+=1
    assert page_count==8
    for c in review['event_contracts']:
        item=next(i for i in pack if i['source']['source_id']==c['symbol'])
        for p in c['proofs']:
            raw=item['pages'][p['page']-1]['text'];assert raw[p['start']:p['end']]==p['quote']
            assert p['source_file']==item['source']['file'] and p['source_sha256']==item['source']['sha256']
            assert ''.join(raw.split()).count(''.join(p['quote'].split()))==1
    modern=next(c for c in review['event_contracts'] if c['symbol']=='sh601599')
    legacy=next(c for c in review['event_contracts'] if c['symbol']=='sz002385')
    assert modern['capital_transfer_tax_exempt'] is True and legacy['capital_transfer_tax_exempt'] is None
    assert '公司本次资本公积金转增股本不扣税' in ''.join(''.join(p['quote'].split()) for p in modern['proofs'])
    old=load('reports_v3/asr_v23/cases.json');results=load('reports_v3/asr_v29/cases.json')
    assert [c['case_id'] for c in old]==spec['all_case_ids']
    selected=[c for c in old if c['case_id'] in spec['share_case_ids']]
    assert [c['case_id'] for c in selected]==spec['share_case_ids']
    frames={a:[pd.read_csv(ROOT/'data_research/asr_v11'/(a+'__'+k+'.csv'),dtype=str).fillna('') for k in ['batches','orders']] for a in {c['account'] for c in selected}}
    catalog=pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv',dtype=str).fillna('')
    calendar=sorted(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
    entry=next(e for e in load('data_research/asr_v8/manifest.json')['results'] if e['symbol']=='sh601599')
    bars=pd.read_parquet(ROOT/'data_research/asr_v8'/entry['bars']['file']).set_index('date');bars.index=bars.index.strftime('%Y-%m-%d')
    status_file=next(e for e in entry['receipts'] if e['file'].endswith('/status.json.gz'))
    flags=json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/status_file['file']).read_bytes()))
    status={r[0]:dict(zip(flags['fields'],r)) for r in flags['rows']}
    interval=next(i for i in load('research/asr_v22_reviewed_suspension.json')['intervals'] if i['symbol']=='sh601599')
    missing=load('research/asr_v22_suspension_marks.json')['missing_holding_dates']['sh601599']
    audits=[];ids=[]
    for c in selected:
        original_component(c,frames)
        for b in branches(c,policy):
            ident=c['case_id']+'__'+b['allocation']+'__'+b['tax_basis']+'__fee_x'+b['fee_multiplier'];ids.append(ident)
            r=next(r for r in results if r['scenario_id']==ident)
            assert all(r[k]==v for k,v in b.items())
            if c['symbol']=='sz002385':
                assert r['status']=='REJECTED' and r['reason']=='CAPITAL_TRANSFER_TAX_SOURCE_UNVERIFIED'
                assert r['books_posted'] is False and r['economic_pnl_cny'] is None and r['original_orders']==c['orders'] and r['source_event']==c['frozen_event']
                assert all(k not in r for k in ['snapshots','receipts','fees','execution_orders'])
            else:
                audits.append(dict(scenario_id=ident,**independent_case(r,c,spec,bars,calendar,catalog,frames,interval,status,missing)))
    assert ids==[r['scenario_id'] for r in results] and len(ids)==len(set(ids))==45
    prior=load('reports_v3/asr_v28/cases.json');dispositions=load('reports_v3/asr_v29/dispositions.json')
    assert [r['case_id'] for r in dispositions]==spec['all_case_ids']
    for c,d in zip(old,dispositions):
        assert d==dict(case_id=c['case_id'],account=c['account'],symbol=c['symbol'],batch_id=c['batch_id'],original_status=c['status'],original_blockers=c['blockers'],
            prior_v28_scenarios=[r['scenario_id'] for r in prior if r['case_id']==c['case_id']],v29_scenarios=[r['scenario_id'] for r in results if r['case_id']==c['case_id']],
            full_strategy_replay_qualified=False,custody_certified=False)
    summary=load('reports_v3/asr_v29/summary.json')
    assert summary['scenario_status_counts']==dict(Counter(r['status'] for r in results))
    assert summary['daily_snapshots']==sum(r['snapshots'] for r in audits)==594
    assert summary['receipt_count']==sum(r['receipts'] for r in audits)==63
    assert summary['missing_observed_nav_snapshots']==sum(s['nav_cny'] is None for r in results for s in r.get('snapshots',[]))==531
    assert summary['unique_missing_observed_dates']==59 and summary['qualified_win_rate'] is None
    value=dict(status='PASS',audited_at=datetime.now(timezone.utc).isoformat(),preregistration_commit='f83b202',result_freeze_commit='a0d0386',
        frozen_old_files_verified=len(spec['frozen_sha256']),frozen_new_files_verified=len(contract['files_sha256']),visual_pages_checked=page_count,
        all45_branches_retained=True,all15_dispositions_retained=True,reconstructed_scenarios=len(audits),explicit_refused_branches=36,
        snapshots_rebuilt=594,receipts_rebuilt=63,simulated_arithmetic_error_cny='0.00',new_share_tax_age_certifications=0,
        real_brokerage_reconciliation=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,
        cases=audits,audit_source_sha256=sha(Path(__file__)))
    return value


if __name__=='__main__':
    try:
        value=run()
    except Exception as exc:
        file=PUB/('audit_failure_'+str(time.time_ns())+'.json')
        with file.open('x') as f:json.dump(dict(error=repr(exc),audit_source_sha256=sha(Path(__file__))),f,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    print(value)
