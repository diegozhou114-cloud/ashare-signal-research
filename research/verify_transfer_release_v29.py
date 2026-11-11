"""Verify publication preservation and challenge the independent reconstruction."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess

import pandas as pd

import audit_transfer_envelope_v29 as audit

ROOT=Path.cwd()
PUB=ROOT/'reports_v3/asr_v29'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()


def run():
    spec=json.loads((ROOT/'research/asr_v29_transfer_envelope.json').read_text())
    contract=json.loads((ROOT/'research/asr_v29_result_contract.json').read_text())
    for group in [spec['frozen_sha256'],contract['files_sha256']]:
        for file,digest in group.items():assert sha(ROOT/file)==digest,file
    assert (ROOT/'audit_transfer_envelope_v29.py').read_bytes()==subprocess.check_output(['git','show','bd46c8f:audit_transfer_envelope_v29.py'],cwd=ROOT)
    record=json.loads((PUB/'evidence_audit.json').read_text())
    assert record['audit_source_sha256']==sha(ROOT/'audit_transfer_envelope_v29.py')
    repeated=audit.run()
    assert repeated['cases']==record['cases']
    prior=json.loads(subprocess.check_output(['git','show',spec['base_commit']+':reports_v3/validation.json'],cwd=ROOT))
    current=json.loads((ROOT/'reports_v3/validation.json').read_text())
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v29_transfer_envelope']==prior['latest_research']
    assert current['latest_research']=='asr_v29_conditional_transfer_envelope'
    assert current[current['latest_research']]['independent_arithmetic_performed'] is True
    for file in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',spec['base_commit']+':'+file],cwd=ROOT).decode()
        heading,body=before.split('\n\n',1);after=(ROOT/file).read_text()
        assert after.startswith(heading+'\n\n') and after.endswith(body),file
    source=next(c for c in audit.load('reports_v3/asr_v23/cases.json') if c['case_id']=='target_3')
    case=next(c for c in audit.load('reports_v3/asr_v29/cases.json') if c['case_id']=='target_3')
    entry=next(e for e in audit.load('data_research/asr_v8/manifest.json')['results'] if e['symbol']=='sh601599')
    bars=pd.read_parquet(ROOT/'data_research/asr_v8'/entry['bars']['file']).set_index('date');bars.index=bars.index.strftime('%Y-%m-%d')
    calendar=sorted(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
    catalog=pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv',dtype=str).fillna('')
    frames={source['account']:[pd.read_csv(ROOT/'data_research/asr_v11'/(source['account']+'__'+k+'.csv'),dtype=str).fillna('') for k in ['batches','orders']]}
    import gzip
    receipt=next(e for e in entry['receipts'] if e['file'].endswith('/status.json.gz'))
    flags=json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()))
    status={r[0]:dict(zip(flags['fields'],r)) for r in flags['rows']}
    interval=next(i for i in audit.load('research/asr_v22_reviewed_suspension.json')['intervals'] if i['symbol']=='sh601599')
    missing=audit.load('research/asr_v22_suspension_marks.json')['missing_holding_dates']['sh601599']
    controls=[]
    for kind in ['snapshot_cash','missing_nav_zeroed','share_receivable_omitted','new_tax_date_invented','receipt_delta',
                 'fee_transfer','execution_quantity','source_event_bonus','availability_date','source_order_row']:
        changed=deepcopy(case)
        if kind=='snapshot_cash':changed['snapshots'][0]['cash']=str(Decimal(changed['snapshots'][0]['cash'])+Decimal('.01'))
        if kind=='missing_nav_zeroed':next(s for s in changed['snapshots'] if s['nav_cny'] is None)['nav_cny']='0.00'
        if kind=='share_receivable_omitted':next(s for s in changed['snapshots'] if s['share_receivable_quantity'])['share_receivable_quantity']=0
        if kind=='new_tax_date_invented':changed['final_tax_lots'][1]['acquired']='2016-06-13'
        if kind=='receipt_delta':changed['receipts'][0]['cash_delta']=str(Decimal(changed['receipts'][0]['cash_delta'])+Decimal('.01'))
        if kind=='fee_transfer':changed['fees'][0]['transfer_fee']=str(Decimal(changed['fees'][0]['transfer_fee'])+Decimal('.01'))
        if kind=='execution_quantity':changed['execution_orders'][1]['quantity']+=1
        if kind=='source_event_bonus':changed['source_event']['bonus_per_share']='1'
        if kind=='availability_date':changed['share_available_after_close']='2016-06-08'
        if kind=='source_order_row':changed['original_orders'][0]['source_order_row']=0
        try:audit.independent_case(changed,source,spec,bars,calendar,catalog,frames,interval,status,missing)
        except AssertionError:controls.append(dict(control=kind,rejected=True))
        else:raise AssertionError('Undetected mutation: '+kind)
    sensitivity=pd.read_csv(PUB/'fee_sensitivity.csv',dtype=str)
    results=audit.load('reports_v3/asr_v29/cases.json')
    assert len(sensitivity)==3 and set(sensitivity.case_id)=={'target_3','target_7','target_11'}
    for row in sensitivity.to_dict('records'):
        base=None;cost=None
        for multiplier in ['1','2','4']:
            r=next(r for r in results if r['case_id']==row['case_id'] and r['fee_multiplier']==multiplier and r['status'].startswith('PASS'))
            assert row['pnl_fee_x'+multiplier]==r['economic_pnl_cny']
            fee=sum(Decimal(f['total']) for f in r['fees'])
            if base is None:base=Decimal(r['economic_pnl_cny']);cost=fee
            assert base-Decimal(r['economic_pnl_cny'])==fee-cost
    report=ROOT/'docs/asr-v29-conditional-transfer-envelope-2026-11-11.md'
    for target in re.findall(r'\]\(([^)]+)\)',report.read_text()):assert (report.parent/target).exists(),target
    value=dict(status='PASS',preregistration_commit='f83b202',result_freeze_commit='a0d0386',independent_arithmetic_commit='bd46c8f',
        frozen_old_files_verified=852,frozen_new_files_verified=20,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        audit_source_matches_success_receipt=True,independent_audit_repeated=True,additional_tamper_controls=controls,
        fee_sensitivity_rows_verified=3,simulated_arithmetic_error_cny='0.00',real_settlement_error_cny=None,qualified_win_rate=None,
        source_script_sha256=sha(Path(__file__)),report_sha256=sha(report),audit_receipt_sha256=sha(PUB/'evidence_audit.json'),
        required_status_sha256={p:sha(ROOT/p) for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']})
    with (PUB/'release_verification.json').open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    print(value)


if __name__=='__main__':
    run()
