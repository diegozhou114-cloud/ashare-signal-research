"""Versioned receipts and frozen-account inventory; never changes market results."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP
import html
import json
from pathlib import Path
import re
import time
import uuid

import numpy as np
import pandas as pd
import requests

from asr_reference_ingest import ROOT, dump, sha
from asr_settlement_v9 import holding_exposures, registry_events
from asr_settlement_v7_scenarios import verified_inputs
from asr_replay_v8 import verified_manifest

SPEC=ROOT/'research/asr_v10_exit_actions.json'
DATA=ROOT/'data_research/asr_v10'
PUB=ROOT/'reports_v3/asr_v10'
BASE=ROOT/'data_research/asr_v8/results'


def request_receipt(name, method, url, **kwargs):
    """Keep every HTTP attempt, including empty/search failures; serial only."""
    spec=json.loads(SPEC.read_text())
    if not re.fullmatch(r'[a-zA-Z0-9_-]+',name):raise ValueError('Invalid receipt name')
    directory=DATA/'http';directory.mkdir(parents=True,exist_ok=True)
    manifest=directory/'manifest.json'
    rows=json.loads(manifest.read_text()) if manifest.exists() else []
    query={k:v for k,v in kwargs.items() if k in ['params','data']}
    for row in rows:
        if row['name']==name and row['url']==url and row['query']==query and row.get('ok'):
            p=directory/row['file']
            if sha(p)!=row['sha256']:raise ValueError('Changed HTTP receipt')
            return p,row
    last=None
    for attempt in range(spec['primary_collection']['attempts']):
        if len(rows)>=spec['primary_collection']['maximum_requests']:raise ValueError('Request budget exhausted')
        row=dict(name=name,method=method,url=url,query=query,observed_at=datetime.now(timezone.utc).isoformat(),ok=False)
        try:
            response=requests.request(method,url,timeout=(5,spec['primary_collection']['timeout_seconds']),**kwargs)
            suffix='.pdf' if response.content.startswith(b'%PDF') else '.bin'
            p=directory/(name+'__'+uuid.uuid4().hex[:12]+suffix);p.write_bytes(response.content)
            row.update(status=response.status_code,response_url=response.url,file=p.name,sha256=sha(p),ok=response.status_code==200)
        except requests.RequestException as exc:row['error']=str(exc)[:600]
        rows.append(row);dump(manifest,rows);last=row
        if row['ok']:return p,row
        time.sleep(.3)
    raise ValueError('HTTP failed: '+str(last))


def query_announcements(symbol,keyword,start,end):
    import hashlib
    name=symbol+'_'+hashlib.sha256((keyword+start+end).encode()).hexdigest()[:10]
    mapping,_=request_receipt('cninfo_stock_map','GET','https://www.cninfo.com.cn/new/data/szse_stock.json')
    ids={v['code']:v['orgId'] for v in json.loads(mapping.read_text())['stockList']}
    stock=symbol[2:]+','+ids[symbol[2:]]
    result=[];total=None
    for page in range(1,21):
        payload=dict(pageNum=str(page),pageSize='30',column='szse',tabName='fulltext',plate='',
                     stock=stock,searchkey=keyword,secid='',category='',trade='',
                     seDate=start+'~'+end,sortName='time',sortType='asc',isHLtitle='true')
        path,receipt=request_receipt(name+'_'+str(page),'POST','https://www.cninfo.com.cn/new/hisAnnouncement/query',data=payload)
        value=json.loads(path.read_text());total=int(value['totalAnnouncement'])
        for v in value.get('announcements') or []:
            result.append(dict(symbol=symbol,code=str(v['secCode']),title=html.unescape(re.sub('<[^>]+>','',v['announcementTitle'])),
                published_date=pd.Timestamp(v['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d'),
                url='https://static.cninfo.com.cn/'+v['adjunctUrl'].lstrip('/'),announcement_id=v['announcementId'],
                query_receipt_sha256=receipt['sha256'],primary_reviewed=False))
        if page*30>=total:break
    if len(result)!=total:raise ValueError('Incomplete announcement pages')
    if any(v['code']!=symbol[2:] for v in result):raise ValueError('Wrong issuer search result')
    return result


def inventory():
    spec=json.loads(SPEC.read_text());p=ROOT/spec['inputs']['summary']
    if sha(p)!=spec['inputs']['summary_sha256']:raise ValueError('Changed frozen summary')
    summary=json.loads(p.read_text())
    for name,digest in summary['all_output_sha256'].items():
        if sha(BASE/name)!=digest:raise ValueError('Changed frozen result '+name)
    manifest=verified_manifest()
    if sha(ROOT/'data_research/asr_v8/manifest.json')!=spec['inputs']['source_manifest_sha256']:raise ValueError('Changed source manifest')
    directory=DATA/'inventory';directory.mkdir(parents=True,exist_ok=False);PUB.mkdir(parents=True,exist_ok=True)
    events,bars,candidate_path=registry_events(manifest,verified_inputs())
    parts=[];overdue=[];orders={};held=set()
    for account in summary['runs']:
        key=account['id'];b=pd.read_csv(BASE/(key+'__batches.csv'),parse_dates=['entry_date','exit_date'])
        held.update(b.symbol)
        exposure=holding_exposures(events,b,pd.Timestamp(spec['evidence_cutoff']));exposure['account']=key;parts.append(exposure)
        late=b[(~b.closed)&b.overdue].copy();late['account']=key;overdue.append(late)
        orders[key]=pd.read_csv(BASE/(key+'__orders.csv'),parse_dates=['date'])
    exposed=pd.concat(parts,ignore_index=True);late=pd.concat(overdue,ignore_index=True)
    unique=exposed.drop_duplicates(['symbol','ex_date']).sort_values(['ex_date','symbol']).copy()
    unique['overdue_symbol']=unique.symbol.isin(late.symbol)
    unique=unique.sort_values(['overdue_symbol','ex_date','symbol'],ascending=[False,True,True])
    detail=[]
    for row in late.to_dict('records'):
        o=orders[row['account']];o=o[o.batch_id.eq(row['batch_id'])]
        fills=o[o.filled_qty.gt(0)];buys=fills[fills.side.eq('buy')];sells=fills[fills.side.eq('sell')]
        b=pd.read_parquet(bars[row['symbol']]);current=b[b.date.ge(row['entry_date'])]
        blocked=o[o.date.ge(row['due_date'])&o.side.eq('sell')&o.filled_qty.eq(0)]
        detail.append(dict(account=row['account'],symbol=row['symbol'],batch_id=int(row['batch_id']),entry_date=str(row['entry_date'].date()),due_date=row['due_date'],
            synthetic_bought_quantity=float(buys.filled_qty.sum()),synthetic_sold_quantity=float(sells.filled_qty.sum()),
            physical_quantity_verified=False,last_source_date=str(b.date.max().date()),
            last_source_valid_date=str(b.loc[b.source_row_valid,'date'].max().date()),
            observed_post_entry_bars=len(current),exit_attempts=len(blocked),
            exit_block_reasons=json.dumps(blocked.reason.value_counts().to_dict(),ensure_ascii=False),
            actual_recovery_cny=None,actual_recovery_date=None,last_mark_is_recovery=False))
    events.to_csv(directory/'observed_event_catalog.csv',index=False)
    exposed.to_csv(directory/'holding_event_exposures.csv',index=False)
    unique.to_csv(PUB/'event_priority.csv',index=False)
    late.to_csv(PUB/'overdue_all_costs.csv',index=False)
    pd.DataFrame(detail).to_csv(PUB/'exit_attempts.csv',index=False)
    table=pd.DataFrame([dict(symbol=s,held_in_frozen_accounts=s in held,old_dividend_query_available=s in set(pd.read_csv(candidate_path).symbol)) for s in sorted(bars)])
    table.to_csv(PUB/'action_coverage_by_symbol.csv',index=False)
    result=dict(name='asr',status='OBSERVED_EXPOSURES_NOT_COMPLETE_ENTITLEMENTS',spec_sha256=sha(SPEC),source_sha256=sha(Path(__file__)),
        accounts=12,held_symbols=len(held),overdue_batches=len(late),overdue_symbols=sorted(late.symbol.unique()),
        observed_catalog_events=len(events),holding_event_rows=len(exposed),unique_observed_holding_events=len(unique),
        primary_verified_observed_events=int(unique.primary_event_verified.sum()),
        record_date_known_events=int(unique.record_date.notna().sum()),factor_proxy_exposure_rows=int(exposed.entitlement_evidence.eq('factor_proxy_only').sum()),
        complete_action_coverage=False,actual_recovery_verified=False,new_win_rate=None,live_trading_approved=False,
        inputs_sha256={str(p.relative_to(ROOT)):sha(p) for p in [p,candidate_path]},
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in list(directory.glob('*.csv'))+list(PUB.glob('*.csv'))})
    dump(PUB/'inventory.json',result);print(json.dumps(result,ensure_ascii=False));return result


def supplement_actions():
    """Add provider candidates; dates never become primary evidence automatically."""
    old=pd.read_csv(DATA/'inventory/observed_event_catalog.csv').replace({np.nan:None})
    source=json.loads((DATA/'new_action_candidates.json').read_text())
    candidates=[]
    for item in source:
        for i,r in enumerate(item.get('source_rows',[])):
            if r.get('F020D') and '2013-01-01'<=r['F020D']<='2026-10-23':
                candidates.append(dict(symbol=item['symbol'],ex_date=r['F020D'],record_date=r.get('F018D'),
                    announcement_date=r.get('F006D'),pay_date=r.get('F023D'),
                    cash_per10=r.get('F012N'),bonus_per10=r.get('F010N'),transfer_per10=r.get('F011N'),
                    source_description=r.get('F007V'),receipt_sha256=item['receipt_sha256'],source_row=i))
    c=pd.DataFrame(candidates);c.to_csv(PUB/'supplemental_action_candidates.csv',index=False)
    rows=[];indexed=old.set_index(['symbol','ex_date'])
    for key in sorted(set(zip(old.symbol,old.ex_date))|set(zip(c.symbol,c.ex_date))):
        base=indexed.loc[key].to_dict() if key in indexed.index else dict(record_date=None,factor_change_observed=False,
            candidate_rows=0,primary_event_verified=False,primary_event_id='',candidate_ids='',issues='primary_event_not_verified')
        matches=c[c.symbol.eq(key[0])&c.ex_date.eq(key[1])]
        dates=set(matches.record_date.dropna())
        if base['record_date']:dates.add(base['record_date'])
        conflict=len(dates)>1
        if not base['primary_event_verified']:base['record_date']=next(iter(dates)) if len(dates)==1 else None
        if base['record_date'] and base['record_date']>=key[1]:base['record_date']=None;conflict=True
        base.update(symbol=key[0],ex_date=key[1],supplemental_candidate_rows=len(matches),record_date_conflict=conflict)
        rows.append(base)
    catalog=pd.DataFrame(rows);catalog.to_csv(DATA/'supplemented_event_catalog.csv',index=False)
    parts=[]
    for account in json.loads((ROOT/'reports_v3/asr_v8/summary.json').read_text())['runs']:
        b=pd.read_csv(BASE/(account['id']+'__batches.csv'))
        part=holding_exposures(catalog,b,pd.Timestamp('2026-10-23'));part['account']=account['id'];parts.append(part)
    exposed=pd.concat(parts,ignore_index=True);unique=exposed.drop_duplicates(['symbol','ex_date']).sort_values(['ex_date','symbol'])
    exposed.to_csv(DATA/'supplemented_holding_exposures.csv',index=False)
    unique.to_csv(PUB/'supplemented_event_priority.csv',index=False)
    prior=pd.read_csv(PUB/'event_priority.csv')
    before=prior[prior.record_date.isna()][['symbol','ex_date']].merge(unique[['symbol','ex_date','record_date']],on=['symbol','ex_date'],how='left')
    result=dict(queried_symbols=len(source),nonempty=sum(bool(v.get('rows')) for v in source),
        empty=[v['symbol'] for v in source if v.get('ok') and not v.get('rows')],failed=[v['symbol'] for v in source if not v.get('ok')],
        new_source_candidate_rows=len(c),holding_exposure_rows=len(exposed),unique_observed_events=len(unique),
        prior_missing_record_events=len(before),prior_missing_record_now_candidate_known=int(before.record_date.notna().sum()),
        unique_record_date_known=int(unique.record_date.notna().sum()),record_date_conflicts=int(unique.record_date_conflict.sum()),
        primary_verified_events=int(unique.primary_event_verified.sum()),
        completeness_proven=False,new_qualified_win_rate=None,
        source_sha256=sha(Path(__file__)),output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [
            PUB/'supplemental_action_candidates.csv',DATA/'supplemented_event_catalog.csv',DATA/'supplemented_holding_exposures.csv',PUB/'supplemented_event_priority.csv']})
    dump(PUB/'action_supplement.json',result);print(json.dumps(result,ensure_ascii=False));return result


def known_delisting_period(case, signal_date, entry_date):
    """Publication date alone gives no intraday availability; require prior date."""
    start=case.get('delisting_period_start');last=case.get('delisting_period_last')
    published=case.get('delisting_period_published_date')
    if not start or not last or not published:return False
    return published<signal_date and start<=entry_date<=last


def entitlement_bounds(quantity,event):
    """Illustrative whole physical shares, not synthetic HFQ or broker receipts."""
    q=Decimal(str(quantity))
    if not q.is_finite() or q<=0 or q!=q.to_integral_value():raise ValueError('Positive whole physical quantity required')
    if not event.get('primary_verified'):raise ValueError('Unreviewed corporate action')
    cash=q*Decimal(event['gross_cash_per_share'])
    initial=q*Decimal(event['announced_initial_cash_per_share_for_natural_person'])
    bonus=q*Decimal(event['bonus_shares_per_share'])
    transfer=q*Decimal(event['capital_transfer_shares_per_share'])
    # These reviewed2013 notices tax cash plus nominal bonus-share income.
    tax=(cash+bonus)*Decimal(event['short_term_total_tax_rate'])
    remaining=tax-(cash-initial)
    if remaining<0:raise ValueError('Inconsistent reviewed withholding')
    shares=q+bonus+transfer
    money=lambda x:str(x.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
    return dict(assumed_physical_quantity=int(q),gross_cash_cny=money(cash),
        announced_initial_pay_cash_cny=money(initial),short_term_additional_tax_reserve_cny=money(remaining),
        short_term_economic_cash_after_total_tax_cny=money(cash-tax),
        resulting_share_lower=int(shares.to_integral_value(rounding=ROUND_FLOOR)),
        resulting_share_upper=int(shares.to_integral_value(rounding=ROUND_CEILING)),
        fractional_allocation_unknown=shares!=shares.to_integral_value(),actual_broker_receipt=False,
        holding_period_assumption='<=1 natural month; independent example, not actual frozen-account FIFO',
        broker_rounding_verified=False)


if __name__=='__main__':inventory()
