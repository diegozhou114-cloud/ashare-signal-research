"""Offline primary quotes, causal risk overlay and immutable-account audit."""
from decimal import Decimal
import json
import re

import pandas as pd
from pypdf import PdfReader

from asr_evidence_v10 import DATA,PUB,BASE,SPEC,known_delisting_period,entitlement_bounds
from asr_reference_ingest import ROOT,dump,sha


def run():
    reviewed=json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())
    requests=json.loads((DATA/'http/manifest.json').read_text())
    for row in requests:
        if row.get('file'):assert sha(DATA/'http'/row['file'])==row['sha256']
    refs=[r for group in ['exit_cases','share_lineages','corporate_actions'] for item in reviewed[group] for r in item['primary_refs']]
    for ref in refs:
        match=next(r for r in requests if r.get('ok') and r['url']==ref['url'] and r['sha256']==ref['sha256'])
        reader=PdfReader(DATA/'http'/match['file'])
        text=re.sub(r'\s+','',reader.pages[ref['page']-1].extract_text() or '')
        assert ref['quote_normalized_whitespace'] in text,(ref['announcement_id'],ref['page'])
    spec=json.loads(SPEC.read_text());summary_path=ROOT/spec['inputs']['summary'];assert sha(summary_path)==spec['inputs']['summary_sha256']
    summary=json.loads(summary_path.read_text())
    assert len(summary['runs'])==12 and summary['model_retrained'] is False
    for name,digest in summary['all_output_sha256'].items():assert sha(BASE/name)==digest,name
    assert sha(ROOT/'models_v3/bundle.joblib')==summary['frozen_model_sha256']
    for name,digest in summary['source_sha256'].items():assert sha(ROOT/name)==digest,name
    for fold in summary['model_folds']:assert sha(ROOT/fold['file'])==fold['sha256']
    completion_path=ROOT/'reports_v3/asr_v9/full_market_completion.json'
    completion=json.loads(completion_path.read_text())
    for name,digest in completion['evidence_sha256'].items():assert sha(ROOT/name)==digest,name
    for name in ['inventory','action_supplement']:
        saved=json.loads((PUB/(name+'.json')).read_text())
        for path,digest in saved['output_sha256'].items():assert sha(ROOT/path)==digest,path
        source=DATA/'source_snapshots'/(saved['source_sha256']+'.py')
        assert sha(source)==saved['source_sha256']
    cases={v['symbol']:v for v in reviewed['exit_cases']}
    assert set(cases)==set(spec['overdue_symbols'])
    assert all(v['actual_recovery_cny'] is None and v['actual_recovery_date'] is None for v in cases.values())
    flags=[];late=[];exposures=[];notices=[]
    for account in summary['runs']:
        key=account['id'];b=pd.read_csv(BASE/(key+'__batches.csv')).fillna({'exit_date':''})
        overdue=b[(~b.closed)&b.overdue];late.append(overdue.assign(account=key))
        for row in overdue.to_dict('records'):
            notice=cases[row['symbol']].get('prior_notice')
            if notice:
                notices.append(dict(account=key,symbol=row['symbol'],batch_id=int(row['batch_id']),
                    signal_date=row['signal_date'],entry_date=row['entry_date'],
                    notice_published_date=notice['published_date'],notice_kind=notice['kind'],
                    known_before_signal=notice['published_date']<row['signal_date'],
                    automatic_exclusion=False,actual_recovery_verified=False))
        for row in b.to_dict('records'):
            case=cases.get(row['symbol'])
            if case and known_delisting_period(case,row['signal_date'],row['entry_date']):
                flags.append(dict(account=key,symbol=row['symbol'],batch_id=int(row['batch_id']),
                    signal_date=row['signal_date'],entry_date=row['entry_date'],
                    published_date=case['delisting_period_published_date'],
                    delisting_period_start=case['delisting_period_start'],delisting_period_last=case['delisting_period_last'],
                    overdue=bool(pd.notna(row['overdue']) and row['overdue']==True),
                    reason='Primary-backed delisting period, excluded by user scope; frozen diagnostic fill retained'))
        for event in reviewed['corporate_actions']:
            selected=b[b.symbol.eq(event['symbol'])&b.entry_date.le(event['record_date'])&
                       (b.exit_date.eq('')|b.exit_date.gt(event['record_date']))]
            exposures.extend(dict(account=key,event_id=event['event_id'],symbol=event['symbol'],batch_id=int(i),
                record_date=event['record_date'],primary_verified=True,physical_quantity_verified=False,
                economic_entitlement_in_synthetic_holding_window_only=True) for i in selected.batch_id)
    all_late=pd.concat(late,ignore_index=True);assert len(all_late)==spec['all_cost_overdue_batches']
    assert set(all_late.symbol)==set(cases)
    flags=pd.DataFrame(flags);flags.to_csv(PUB/'causal_delisting_entry_flags.csv',index=False)
    late_keys=set(zip(all_late.account,all_late.batch_id))
    flagged_late={(r.account,r.batch_id) for r in flags.itertuples() if r.overdue}
    assert flagged_late==set(zip(flags.account,flags.batch_id)).intersection(late_keys)
    pd.DataFrame(notices).to_csv(PUB/'overdue_prior_notices.csv',index=False)
    pd.DataFrame(exposures).to_csv(PUB/'new_primary_holding_exposures.csv',index=False)
    catalog=pd.read_csv(PUB/'supplemented_event_priority.csv')
    catalog['source_catalog_issues']=catalog.issues
    catalog['source_entitlement_evidence']=catalog.entitlement_evidence
    catalog['new_primary_event_id']=''
    for event in reviewed['corporate_actions']:
        selected=catalog.symbol.eq(event['symbol'])&catalog.ex_date.eq(event['ex_date'])
        assert selected.sum()==1 and not catalog.loc[selected,'primary_event_verified'].any()
        assert catalog.loc[selected,'record_date'].iloc[0]==event['record_date']
        catalog.loc[selected,'primary_event_verified']=True
        catalog.loc[selected,'primary_event_id']=event['event_id']
        catalog.loc[selected,'new_primary_event_id']=event['event_id']
    catalog.loc[catalog.primary_event_verified,'entitlement_evidence']='primary_record_close_synthetic_window'
    catalog['physical_quantity_verified']=False
    for i,row in catalog.iterrows():
        resolved=set()
        if pd.notna(row['record_date']):resolved.add('record_date_unknown')
        if row['primary_event_verified']:resolved.add('primary_event_not_verified')
        catalog.loc[i,'issues']='|'.join(v for v in str(row['issues'] if pd.notna(row['issues']) else '').split('|') if v and v not in resolved)
    catalog.to_csv(PUB/'reviewed_event_priority.csv',index=False)
    fixtures=[]
    for event in reviewed['corporate_actions']:
        x=entitlement_bounds(1000,event)
        if event['announced_short_term_additional_tax_per_share'] is not None:
            expected=(Decimal(event['announced_short_term_additional_tax_per_share'])*1000).quantize(Decimal('.01'))
            assert abs(Decimal(x['short_term_additional_tax_reserve_cny'])-expected)<=Decimal('.01')
        fixtures.append(dict(event_id=event['event_id'],**x))
    dump(PUB/'entitlement_examples.json',fixtures)
    pdfs={r['sha256'] for r in requests if r.get('ok') and r.get('file','').endswith('.pdf')}
    assert len(requests)<=spec['primary_collection']['maximum_requests']
    assert len(pdfs)<=spec['primary_collection']['max_documents']
    assert all(r['published_date']<=spec['evidence_cutoff'] for r in refs)
    supplement=json.loads((PUB/'action_supplement.json').read_text());old=json.loads((PUB/'inventory.json').read_text())
    public=dict(name='asr',status='PASS_EVIDENCE_AUDIT_COMPLETE_SETTLEMENT_STILL_BLOCKED',accounts_unchanged=12,
        account_output_hashes_unchanged=len(summary['all_output_sha256']),historical_model_hashes_unchanged=len(summary['model_folds']),
        previous_completion_sha256=sha(completion_path),previous_evidence_files_unchanged=len(completion['evidence_sha256']),
        reviewed_exit_symbols=len(cases),overdue_batches=len(all_late),
        primary_document_quotes_checked=len(refs),reviewed_document_count=len({r['sha256'] for r in refs}),
        downloaded_pdf_versions=len(pdfs),http_attempts=len(requests),http_failures=sum(not r['ok'] for r in requests),
        causal_delisting_entry_flags=len(flags),flagged_overdue_batches=int(flags.overdue.sum()),
        flagged_5bps_asr_overdue=int((flags.account.eq('expanded__asr__5bps')&flags.overdue).sum()),
        overdue_prior_notice_rows=len(notices),overdue_notices_known_before_signal=sum(r['known_before_signal'] for r in notices),
        new_primary_action_events=len(reviewed['corporate_actions']),new_primary_holding_exposures=len(exposures),
        unique_observed_holding_events=supplement['unique_observed_events'],
        primary_verified_observed_events=old['primary_verified_observed_events']+len(reviewed['corporate_actions']),
        remaining_unverified_observed_events=supplement['unique_observed_events']-old['primary_verified_observed_events']-len(reviewed['corporate_actions']),
        candidate_record_dates_added=supplement['prior_missing_record_now_candidate_known'],
        missing_record_dates=supplement['unique_observed_events']-supplement['unique_record_date_known'],
        standalone_1000_share_examples=len(fixtures),full_pit=False,full_action_coverage=False,actual_account_recovery_verified=False,
        full_model_real_settlement=False,qualified_live_win_rate=None,live_trading_approved=False,
        source_sha256={name:sha(ROOT/name) for name in ['asr_evidence_v10.py','asr_collect_evidence_v10.py','audit_asr_evidence_v10.py']},
        reviewed_facts_sha256=sha(ROOT/'research/asr_v10_reviewed_evidence.json'),spec_sha256=sha(SPEC),
        checks=['Every raw HTTP content hash, failed attempts retained','Every reviewed quote on exact PDF page',
            'Every overdue symbol from all12 accounts covered, recovery kept unknown',
            'Only prior-date announcements can flag historical entry; no future or same-day time assumption',
            'All frozen account/model/source hashes unchanged','All six newly reviewed corporate actions linked to actual held dates',
            'Announced2013 initial withholding plus short-term supplement; no invented broker debit',
            'Fractional shares remain allocation bounds; no synthetic HFQ input as physical holdings'],
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'causal_delisting_entry_flags.csv',PUB/'overdue_prior_notices.csv',PUB/'new_primary_holding_exposures.csv',PUB/'reviewed_event_priority.csv',PUB/'entitlement_examples.json']})
    assert all(any(x['event_id']==v['event_id'] for x in exposures) for v in reviewed['corporate_actions'])
    assert int(catalog.primary_event_verified.sum())==public['primary_verified_observed_events']
    dump(PUB/'evidence_audit.json',public);print(json.dumps(public,ensure_ascii=False));return public


if __name__=='__main__':run()
