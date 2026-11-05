"""Historical evidence, with explicit unknowns and separate global PIT gates."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from asr_reference_ingest import dump, sha
from reference_audit import read_snapshot, security_master, audited_name_events

ROOT = Path(__file__).resolve().parent


def status_rows(receipt, symbol, bars=None):
    if receipt.get('error_code')!='0':
        raise ValueError('Provider error is not coverage')
    fields = ['date','code','open','close','volume','tradestatus','isST']
    if receipt['fields'] != fields:
        raise ValueError('Unexpected Baostock schema')
    x = pd.DataFrame(receipt['rows'],columns=fields)
    x['date'] = pd.to_datetime(x.date,errors='raise')
    if x.date.duplicated().any():
        raise ValueError('Duplicate status date')
    start,end = receipt['query']['start'],receipt['query']['end']
    if not x.date.between(start,end).all():
        raise ValueError('Status outside requested interval')
    x['identity_conflict'] = x.code.ne(symbol[:2]+'.'+symbol[2:])
    x['is_st'] = x.isST.map({'0':False,'1':True}).astype('boolean')
    x['is_suspended'] = x.tradestatus.map({'0':True,'1':False}).astype('boolean')
    x['price_conflict'],x['volume_conflict'] = False,False
    if bars is not None:
        ref = bars[['date','raw_open','raw_close','volume_shares']]
        x = x.merge(ref,on='date',how='left',validate='one_to_one')
        for field in ['open','close']:
            actual = pd.to_numeric(x[field],errors='coerce')
            compare = x['raw_'+field]
            mismatch = compare.notna() & (actual.isna() | ((actual-compare).abs()>.011))
            x['price_conflict'] |= mismatch
        volume = pd.to_numeric(x.volume,errors='coerce')
        x['volume_conflict'] = x.volume_shares.notna() & (volume.isna() | ((volume-x.volume_shares).abs()>100))
    x.loc[x.identity_conflict|x.price_conflict,['is_st','is_suspended']] = pd.NA
    x['observed_at'] = receipt['observed_at']
    x['source_effective_date'] = x.date
    x['publication_time_verified'] = False
    return x[['date','is_st','is_suspended','identity_conflict','price_conflict','volume_conflict',
              'observed_at','source_effective_date','publication_time_verified']]


def daily_status(symbol, calendar, bars, master, events, evidence):
    result = pd.DataFrame({'date':calendar})
    result['symbol'] = symbol
    if evidence is None:
        result['is_st'] = pd.Series(pd.NA,index=result.index,dtype='boolean')
        result['is_suspended'] = pd.Series(pd.NA,index=result.index,dtype='boolean')
        for field in ['identity_conflict','price_conflict','volume_conflict']:result[field]=False
        result['observed_at'] = None
    else:
        result = result.merge(evidence,on='date',how='left',validate='one_to_one')
        for field in ['identity_conflict','price_conflict','volume_conflict']:
            result[field] = result[field].astype('boolean').fillna(False).astype(bool)
    result['is_st'] = result.is_st.astype('boolean')
    result['is_suspended'] = result.is_suspended.astype('boolean')
    result['has_original_bar'] = result.date.isin(bars.date) if bars is not None else False
    m = master[master.symbol.eq(symbol)]
    interval = pd.Series(False,index=result.index)
    if len(m)==1 and m.identity_issues.iloc[0]=='':
        row = m.iloc[0]
        interval = result.date.ge(row.listing_date)
        if pd.notna(row.delisting_date):interval &= result.date.lt(row.delisting_date)
    result['within_reported_listing_interval'] = interval
    past = events[events.symbol.eq(symbol)&events.name_chain_issue.eq('')]
    if len(past):
        name = pd.merge_asof(result[['date']].sort_values('date'),
                    past[['effective_date','after_name_state']].sort_values('effective_date'),
                    left_on='date',right_on='effective_date',direction='backward')
        result['name_risk_evidence'] = name.after_name_state.isin(['risk_warning_name','exit_name'])
    else:
        result['name_risk_evidence'] = False
    result['status_name_conflict'] = result.name_risk_evidence & result.is_st.eq(False).fillna(False)
    # Pre2016 negative flags are retained as source evidence but are not validated
    # by the pinned reference adapter's supported ST reconstruction scope.
    result['negative_st_history_validated'] = result.date.ge('2016-01-01')
    result['eligible_reconstructed'] = (interval & result.has_original_bar &
                result.is_st.eq(False).fillna(False) & result.is_suspended.eq(False).fillna(False) &
                ~result.status_name_conflict & result.negative_st_history_validated)
    result['publication_time_verified'] = False
    result['pit_eligible'] = False
    result['strict_eligible'] = False
    result['global_pit_blocked'] = True
    return result


def action_rows(receipt, symbol):
    """CNInfo ratios are per TEN shares; verify them against the scheme text."""
    out = []
    for n,row in enumerate(receipt['rows']):
        scheme = str(row.get('实施方案分红说明') or '')
        cash = pd.to_numeric(row.get('派息比例'),errors='coerce')
        bonus = pd.to_numeric(row.get('送股比例'),errors='coerce')
        transfer = pd.to_numeric(row.get('转增比例'),errors='coerce')
        if pd.isna(bonus) and '送' not in scheme:bonus=0.
        if pd.isna(transfer) and '转' not in scheme:transfer=0.
        dates = {key:pd.to_datetime(row.get(field),errors='coerce') for key,field in
                 [('announcement_date','实施方案公告日期'),('record_date','股权登记日'),
                  ('ex_date','除权日'),('pay_date','派息日'),('share_credit_date','股份到账日')]}
        issues = []
        if not np.isfinite(cash) or cash<0:issues.append('cash_ratio_unknown')
        stated = re.search(r'10(?:\.0+)?(?:股)?派\s*([0-9]+(?:\.[0-9]+)?)',scheme)
        if stated is None or not np.isfinite(cash) or abs(float(stated.group(1))-cash)>1e-8:
            issues.append('per10_units_not_corroborated_by_scheme')
        if any(pd.isna(dates[k]) for k in ['announcement_date','record_date','ex_date','pay_date']):issues.append('missing_cash_dates')
        if all(pd.notna(dates[k]) for k in ['announcement_date','record_date','ex_date','pay_date']):
            if not dates['announcement_date']<=dates['record_date']<dates['ex_date']<=dates['pay_date']:
                issues.append('invalid_cash_date_order')
        if pd.isna(bonus) or pd.isna(transfer) or bonus!=0 or transfer!=0:issues.append('share_action_requires_verification')
        if pd.notna(dates['ex_date']) and dates['ex_date']<pd.Timestamp('2015-09-08'):issues.append('pre2015_tax_rule_not_implemented')
        event = dict(symbol=symbol,source_row=n,scheme=scheme,
                     cash_per_share=None if pd.isna(cash) else float(cash/10),
                     bonus_per_share=None if pd.isna(bonus) else float(bonus/10),
                     transfer_per_share=None if pd.isna(transfer) else float(transfer/10),
                     observed_at=receipt['observed_at'],primary_verified=False,settlement_supported=False,
                     candidate_cash_schema_ok=not issues,issues='|'.join(issues))
        event.update({k:None if pd.isna(v) else str(v.date()) for k,v in dates.items()})
        event['in_evaluation_window'] = (pd.notna(dates['ex_date']) and
              pd.Timestamp('2013-01-01')<=dates['ex_date']<=pd.Timestamp('2026-10-23'))
        event['event_id'] = __import__('hashlib').sha256(json.dumps(
                    {k:event[k] for k in ['symbol','record_date','ex_date','cash_per_share','bonus_per_share','transfer_per_share']},sort_keys=True).encode()).hexdigest()[:24]
        out.append(event)
    return pd.DataFrame(out)


def factor_gaps(symbol, bars, actions):
    """Diagnose factor changes; a date match is never automatic verification."""
    out = []
    if bars is None:return out
    b = bars.sort_values('date').reset_index(drop=True)
    factors = pd.to_numeric(b.adjust_factor,errors='raise')
    changed = (factors/factors.shift()-1).abs().gt(1e-5) & b.date.ge('2013-01-01')
    for i in b.index[changed]:
        previous,current = b.iloc[i-1],b.iloc[i]
        matches = actions.iloc[:0] if actions.empty else actions[
            pd.to_datetime(actions.ex_date).gt(previous.date)&pd.to_datetime(actions.ex_date).le(current.date)]
        issues = []
        if len(matches)==0:issues.append('no_candidate_event')
        elif len(matches)>1:issues.append('multiple_candidate_events')
        expected = None
        actual = float(current.adjust_factor/previous.adjust_factor)
        if len(matches)==1:
            e=matches.iloc[0]
            if not e.candidate_cash_schema_ok:issues.append('candidate_schema_incomplete_or_unsupported')
            if e.bonus_per_share==0 and e.transfer_per_share==0 and pd.notna(e.cash_per_share):
                denominator=previous.raw_close-e.cash_per_share
                if denominator>0:
                    expected=float(previous.raw_close/denominator)
                    if abs(actual-expected)>2e-4:issues.append('cash_only_factor_ratio_disagreement')
        verified=len(matches)==1 and bool(matches.iloc[0].get('primary_verified',False))
        if not verified:issues.append('primary_event_not_verified')
        out.append(dict(symbol=symbol,previous_bar_date=str(previous.date.date()),
             factor_observed_date=str(current.date.date()),factor_ratio=actual,
             candidate_events=len(matches),candidate_event_ids='|'.join(matches.event_id) if len(matches) else '',
             expected_cash_only_ratio=expected,issues='|'.join(issues),
             primary_event_verified=verified,settlement_qualified=False))
    return out


def run():
    data = ROOT/'data_research/asr_v6'
    collection = json.loads((data/'collection_all.json').read_text())
    if not collection['complete']:raise ValueError('Collection not complete')
    recovery_path=data/'st_recovery/manifest.json'
    recovery=json.loads(recovery_path.read_text())
    if not recovery['complete']:raise ValueError('Recovery not complete')
    recovered={r['symbol']:r for r in recovery['results']}
    verified_path=ROOT/'research/asr_v6_verified_cash_event.json'
    verified=json.loads(verified_path.read_text())
    if sha(data/'cmb_2024_primary.pdf')!=verified['primary_sha256']:raise ValueError('Primary PDF changed')
    reference = json.loads((ROOT/'reports_v3/reference_audit.json').read_text())
    snap_manifest,frames = read_snapshot(ROOT/'data_akshare'/reference['input_run_id'])
    master = security_master(frames,snap_manifest['retrieved_at'])
    events = audited_name_events(frames['sz_name_changes'])
    original = ROOT/'data_research/time_extension_v4'
    manifest = json.loads((original/'manifest.json').read_text())
    bench = pd.read_csv(original/'bars/sh000300.csv',parse_dates=['date'])
    calendar = pd.DatetimeIndex(bench.loc[bench.date.ge('2013-01-01'),'date'])
    cohort = set(pd.read_csv(ROOT/'research/frozen_universe_v4.csv').symbol)-{'sz000564'}
    directory = data/'qualified';directory.mkdir(exist_ok=False)
    master.to_csv(directory/'security_master.csv',index=False)
    summaries,actions,failures,year_parts,gaps = [],[],[],[],[]
    for symbol in collection['requested_symbols']:
        bars_path = original/'bars'/(symbol+'.csv')
        bars = pd.read_csv(bars_path,parse_dates=['date']) if bars_path.exists() else None
        if bars is not None and sha(bars_path)!=manifest['files'][bars_path.name]:raise ValueError('Mutated bars')
        evidence = None
        symbol_actions = pd.DataFrame()
        for source in ['st','actions']:
            status = json.loads((data/source/(symbol+'__status.json')).read_text())
            path = data/source/(symbol+'.json')
            if source=='st' and not status['ok'] and symbol in recovered:
                status=recovered[symbol]
                if status['ok']:path=data/'st_recovery'/status['file']
            if not status['ok']:
                failures.append(dict(symbol=symbol,source=source,errors=status.get('errors',status.get('attempts'))));continue
            if sha(path)!=status['sha256']:raise ValueError('Mutated source receipt')
            receipt = json.loads(path.read_text())
            for item in receipt.get('http_receipts',[]):
                if sha(path.parent/item['file'])!=item['sha256']:raise ValueError('Mutated HTTP receipt')
            try:
                if source=='st':evidence=status_rows(receipt,symbol,bars)
                else:
                    symbol_actions=action_rows(receipt,symbol)
                    if symbol==verified['symbol'] and len(symbol_actions):
                        match=pd.Series(True,index=symbol_actions.index)
                        for key in ['announcement_date','record_date','ex_date','pay_date']:
                            match &= symbol_actions[key].eq(verified[key])
                        for key in ['cash_per_share','bonus_per_share','transfer_per_share']:
                            match &= (symbol_actions[key]-float(verified[key])).abs().lt(1e-10)
                        if int(match.sum())!=1:raise ValueError('Primary event not uniquely matched to source')
                        symbol_actions.loc[match,'primary_verified']=True
                        symbol_actions.loc[match,'primary_sha256']=verified['primary_sha256']
                        # Cash-event support is deliberately narrower than full
                        # portfolio settlement and remains conditional on tax scope.
                        symbol_actions.loc[match,'settlement_supported']=True
                        symbol_actions.loc[match,'settlement_scope']='cash_only_post2015_transfer_within28days'
                    actions.append(symbol_actions)
            except (ValueError,KeyError,TypeError) as exc:
                # Quarantine the entire malformed symbol/source; do not drop it
                # from the requested cohort or infer normal status/no dividend.
                failures.append(dict(symbol=symbol,source=source,qualification_error=str(exc)))
        gaps.extend(factor_gaps(symbol,bars,symbol_actions))
        daily = daily_status(symbol,calendar,bars,master,events,evidence)
        daily.to_csv(directory/(symbol+'.csv.gz'),index=False,compression={'method':'gzip','mtime':0})
        onbars = daily[daily.has_original_bar]
        counts = dict(symbol=symbol,original_cohort=symbol in cohort,calendar_rows=len(daily),
                      original_bar_rows=len(onbars),st_known_on_bars=int(onbars.is_st.notna().sum()),
                      st_days_on_bars=int(onbars.is_st.eq(True).sum()),
                      provider_rows=0 if evidence is None else len(evidence),
                      provider_st_days=0 if evidence is None else int(evidence.is_st.eq(True).sum()),
                      st_unknown_on_bars=int(onbars.is_st.isna().sum()),
                      suspension_unknown_on_bars=int(onbars.is_suspended.isna().sum()),
                      status_name_conflicts=int(daily.status_name_conflict.sum()),
                      price_conflicts=int(daily.price_conflict.sum()),volume_conflicts=int(daily.volume_conflict.sum()),
                      identity_conflicts=int(daily.identity_conflict.sum()),
                      reconstructed_eligible_rows=int(daily.eligible_reconstructed.sum()),strict_eligible_rows=0)
        summaries.append(counts)
        if symbol in cohort:
            for year,g in onbars.groupby(onbars.date.dt.year):
                year_parts.append(dict(year=int(year),rows=len(g),st_known=int(g.is_st.notna().sum()),
                       st_unknown=int(g.is_st.isna().sum()),
                       st_days=int(g.is_st.eq(True).sum()),price_conflicts=int(g.price_conflict.sum()),
                       name_conflicts=int(g.status_name_conflict.sum()),reconstructed_eligible=int(g.eligible_reconstructed.sum())))
    a = pd.concat(actions,ignore_index=True) if actions else pd.DataFrame()
    a.to_csv(directory/'corporate_action_candidates.csv',index=False)
    pd.DataFrame(gaps).to_csv(directory/'factor_event_gaps.csv',index=False)
    counts = pd.DataFrame(summaries);counts.to_csv(directory/'coverage_by_symbol.csv',index=False)
    years = pd.DataFrame(year_parts).groupby('year').sum().reset_index()
    years.to_csv(directory/'coverage_by_year.csv',index=False)
    # Whole-master interval counts include delisted names and future IPO exclusions.
    membership=[]
    for year in range(2013,2027):
        d=calendar[calendar.year==year].max()
        good=master.identity_issues.eq('')&master.listing_date.le(d)&(master.delisting_date.isna()|master.delisting_date.gt(d))
        membership.append(dict(asof=str(d.date()),within_reported_interval=int(good.sum()),
                         currently_delisted_included=int((good&master.snapshot_status.eq('delisted')).sum()),
                         ambiguous_identity=int(master.identity_issues.ne('').sum()),pit_exact=False))
    result=dict(name='asr',phase='asr-v6-data-qualification',status='PARTIAL_DATA_IMPROVEMENT_STRICT_BLOCKED',
                source_sha256=sha(Path(__file__)),collection_sha256=sha(data/'collection_all.json'),
                initial_collector_sha256=collection['source_sha256'],recovery_manifest_sha256=sha(recovery_path),
                serial_recovery_requested=len(recovery['results']),serial_recovery_success=sum(r['ok'] for r in recovery['results']),
                security_master_symbols=master.symbol.nunique(),security_master_retired=int(master.snapshot_status.eq('delisted').sum()),
                ambiguous_identity=master.loc[master.identity_issues.ne(''),'symbol'].tolist(),
                whole_master_interval_snapshots=membership,requested_symbols=collection['requested_symbols'],
                original_cohort=599,by_symbol=summaries,by_year=years.to_dict(orient='records'),
                failures=failures,action_candidates=len(a),cash_schema_candidates=int(a.candidate_cash_schema_ok.sum()) if len(a) else 0,
                factor_changes=len(gaps),factor_gap_counts=pd.Series([v for g in gaps for v in g['issues'].split('|') if v]).value_counts().to_dict(),
                action_candidates_in_evaluation_window=int(a.in_evaluation_window.sum()) if len(a) else 0,
                primary_verified_actions=int(a.primary_verified.sum()) if len(a) else 0,
                verified_event_manifest_sha256=sha(verified_path),
                strict_eligible_rows=0,model_retrained=False,metrics_recomputed=False,
                early_negative_st_evidence='Pre2016 explicit0 flags retained but not accepted as validated nonST; this is a conservative evidence boundary, not asserted provider unavailability',
                historical_universe_complete=False,historical_st_complete=False,live_trading_approved=False,
                output_sha256={p.name:sha(p) for p in directory.iterdir() if p.is_file()})
    dump(directory/'summary.json',result)
    pub=ROOT/'reports_v3/asr_v6';pub.mkdir(exist_ok=True)
    dump(pub/'data_qualification.json',result)
    counts.to_csv(pub/'coverage_by_symbol.csv',index=False);years.to_csv(pub/'coverage_by_year.csv',index=False)
    pd.DataFrame(gaps).to_csv(pub/'factor_event_gaps.csv',index=False)
    print('QUALIFICATION COMPLETE',len(summaries),'symbols',len(a),'action candidates, failures',len(failures),flush=True)


if __name__=='__main__':run()
