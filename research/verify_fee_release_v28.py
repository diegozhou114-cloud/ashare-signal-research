from copy import deepcopy
from decimal import Decimal
import hashlib,json,re,subprocess
from pathlib import Path
import pandas as pd
import audit_fee_scenarios_v28 as audit

root=Path.cwd();pub=root/'reports_v3/asr_v28'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
spec=json.loads((root/'research/asr_v28_disclosed_fees.json').read_text())
contract=json.loads((root/'research/asr_v28_scenario_contract.json').read_text())
for group in [spec['frozen_sha256'],contract['files_sha256']]:
 for file,digest in group.items():assert sha(root/file)==digest,file
record=json.loads((pub/'evidence_audit.json').read_text())
assert sha(root/'audit_fee_scenarios_v28.py')==record['audit_source_sha256']
assert (root/'audit_fee_scenarios_v28.py').read_bytes()==subprocess.check_output(['git','show','91fa09c:audit_fee_scenarios_v28.py'])
prior=json.loads(subprocess.check_output(['git','show',spec['base_commit']+':reports_v3/validation.json']))
current=json.loads((root/'reports_v3/validation.json').read_text())
assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
assert current['prior_latest_research_before_v28_disclosed_fees']==prior['latest_research']
for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
 before=subprocess.check_output(['git','show',spec['base_commit']+':'+name]).decode()
 after=(root/name).read_text();heading,old_body=before.split('\n\n',1)
 assert after.startswith(heading+'\n\n') and after.endswith(old_body),name
old=json.loads((root/'reports_v3/asr_v23/cases.json').read_text())
results=json.loads((pub/'cases.json').read_text());source=old[0];case=results[0]
entry=next(e for e in json.loads((root/'data_research/asr_v8/manifest.json').read_text())['results'] if e['symbol']==source['symbol'])
bars=pd.read_parquet(root/'data_research/asr_v8'/entry['bars']['file']).set_index('date');bars.index=bars.index.strftime('%Y-%m-%d')
calendar=sorted(pd.read_csv(root/'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
catalog=pd.read_csv(root/'data_research/asr_v13/canonical_event_catalog.csv')
account=source['account'];frames={account:[pd.read_csv(root/'data_research/asr_v11'/(account+'__'+kind+'.csv'),dtype=str).fillna('') for kind in ['batches','orders']]}
audit.independent_case(case,source,spec,bars,calendar,catalog,frames)
controls=[]
for kind in ['snapshot_cash','receipt_cash','fee_commission','event_tax_conflict','sell_quantity']:
 altered=deepcopy(case)
 if kind=='snapshot_cash':altered['snapshots'][0]['cash']=str(Decimal(altered['snapshots'][0]['cash'])+Decimal('.01'))
 if kind=='receipt_cash':altered['receipts'][0]['cash_delta']=str(Decimal(altered['receipts'][0]['cash_delta'])+Decimal('.01'))
 if kind=='fee_commission':altered['fees'][0]['commission']=str(Decimal(altered['fees'][0]['commission'])+Decimal('.01'))
 if kind=='event_tax_conflict':altered['source_event']['tax_conflict']=True
 if kind=='sell_quantity':altered['original_orders'][1]['quantity']+=100
 try:audit.independent_case(altered,source,spec,bars,calendar,catalog,frames)
 except AssertionError:controls.append(dict(control=kind,rejected=True))
 else:raise AssertionError('Undetected '+kind)
sensitivity=pd.read_csv(pub/'fee_sensitivity.csv',dtype=str)
assert len(sensitivity)==9 and set(sensitivity.case_id)==set(spec['fee_only_case_ids'])
for multiplier in ['1','2','4']:
 for row in sensitivity.to_dict('records'):
  result=next(c for c in results if c['scenario_id']==row['case_id']+'__fee_x'+multiplier)
  assert row['pnl_fee_x'+multiplier]==result['economic_pnl_cny']
report=root/'docs/asr-v28-disclosed-fee-scenarios-2026-11-11.md'
for target in re.findall(r'\]\(([^)]+)\)',report.read_text()):
 assert (report.parent/target).exists(),target
value=dict(status='PASS',preregistration_commit='f6fd09f',result_freeze_commit='ef4b350',independent_arithmetic_commit='91fa09c',
 frozen_old_files_verified=len(spec['frozen_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
 prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,audit_code_matches_success_receipt=True,
 fee_sensitivity_membership_rows=9,additional_audit_tamper_controls=controls,qualified_win_rate=None,
 source_script_sha256=sha(Path(__file__)),report_sha256=sha(report),audit_sha256=sha(pub/'evidence_audit.json'),
 required_status_sha256={p:sha(root/p) for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']})
with (pub/'release_verification.json').open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
print(value)
