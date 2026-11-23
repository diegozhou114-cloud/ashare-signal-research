"""Audit the observed all-primary 8-request dividend source shape only."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def verify():
    protocol = 'research/asr_v83_dividend_sources.json';spec = read(protocol)
    public,directory = ROOT / spec['report_directory'],ROOT / spec['data_directory']
    summary = read(public / 'summary.json')
    assert summary['protocol_sha256'] == sha(protocol)
    for p,h in spec['frozen_sha256'].items():assert sha(p) == h,p
    for p,h in summary['evidence_sha256'].items():assert sha(p) == h,p
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    assert summary['actual_http_requests'] == 8 and len(summary['cases']) == 4
    assert [dict(symbol=r['symbol'],target_date=r['target_date']) for r in summary['cases']] == spec['cases']
    facts,requests = [],0
    for case in summary['cases']:
        assert case['source_available'] and case['selected_provider'] == 'eastmoney'
        assert not case['primary_issuer_terms_verified'] and not case['account_settlement_ready']
        assert len(case['attempts']) == 1 and case['attempts'][0]['ok']
        attempt = case['attempts'][0];base = directory / case['symbol'] / 'eastmoney'
        bodies = []
        for n in ['01','02']:
            request = read(base / 'http' / n / 'request.json');receipt = read(base / 'http' / n / 'receipt.json')
            response = base / 'http' / n / 'response.bin'
            assert request['url'] == receipt['url'] == 'https://datacenter-web.eastmoney.com/api/data/v1/get'
            assert request['method'].lower() == 'get' and request['params'] == receipt['params']
            params = request['params']
            assert params['reportName'] == 'RPT_SHAREBONUS_DET' and params['columns'] == 'ALL'
            assert params['filter'] == '(SECURITY_CODE="'+case['symbol'][2:]+'")'
            assert str(params['pageNumber']) == '1' and str(params['pageSize']) == '500'
            assert receipt['ok'] and receipt['http_status'] == 200
            assert receipt['retries'] == receipt['redirects_followed'] == 0
            assert receipt['response_sha256'] == sha(response)
            assert datetime.fromisoformat(spec['registered_at']) <= datetime.fromisoformat(receipt['started_at']) <= datetime.fromisoformat(receipt['finished_at'])
            body = read(response);assert body['success']
            assert body['result']['pages'] == 1 and len(body['result']['data']) == body['result']['count']
            bodies.append(body);requests += 1
        assert bodies[0]['result'] == bodies[1]['result']
        rows = bodies[1]['result']['data']
        assert all(r['SECURITY_CODE'] == case['symbol'][2:] for r in rows)
        assert len(rows) == attempt['table_rows']
        raw_matches = [r for r in rows if str(r['EX_DIVIDEND_DATE']).startswith(case['target_date'])]
        assert len(raw_matches) == attempt['matching_ex_date_rows'] == 1
        row = raw_matches[0]
        assert sha(attempt['table']) == attempt['table_sha256'] and sha(attempt['matches']) == attempt['matches_sha256']
        table = pd.read_csv(ROOT / attempt['table']);match = pd.read_csv(ROOT / attempt['matches'])
        assert len(table) == len(rows) and len(match) == 1
        assert pd.to_datetime(table['除权除息日'],errors='coerce').dt.strftime('%Y-%m-%d').eq(case['target_date']).sum() == 1
        for raw,col in [('EQUITY_RECORD_DATE','股权登记日'),('EX_DIVIDEND_DATE','除权除息日'),('NOTICE_DATE','最新公告日期')]:
            assert str(row[raw])[:10] == match.iloc[0][col]
        assert match.iloc[0]['方案进度'] == row['ASSIGN_PROGRESS'] == '实施分配'
        assert match.iloc[0]['现金分红-现金分红比例描述'] == row['IMPL_PLAN_PROFILE']
        descriptor = re.fullmatch(r'10派(\d+(?:\.\d+)?)元\(含税,扣税后\d+(?:\.\d+)?元\)',row['IMPL_PLAN_PROFILE'])
        assert descriptor is not None
        amount_per10 = Decimal(descriptor[1])
        assert amount_per10 == Decimal(str(row['PRETAX_BONUS_RMB'])) == Decimal(str(match.iloc[0]['现金分红-现金分红比例']))
        facts.append(dict(symbol=case['symbol'],name=row['SECURITY_NAME_ABBR'],target_date=case['target_date'],
            record_date=str(row['EQUITY_RECORD_DATE'])[:10],provider_notice_date=str(row['NOTICE_DATE'])[:10],
            provider_report_period=str(row['REPORT_DATE'])[:10],provider_plan_notice_date=str(row['PLAN_NOTICE_DATE'])[:10],
            plan_description=row['IMPL_PLAN_PROFILE'],provider_cash_cny_per10=str(amount_per10),
            provider_cash_cny_per_eligible_share=str(amount_per10/10),
            bonus_and_transfer_fields_unknown=all(row[k] is None for k in ['BONUS_IT_RATIO','BONUS_RATIO','IT_RATIO']),
            official_ex_reference_cash_per_total_share=None,primary_issuer_terms_verified=False,account_settlement_ready=False,
            raw_response=str((base / 'http/02/response.bin').relative_to(ROOT)),raw_response_sha256=sha(base / 'http/02/response.bin')))
    assert requests == summary['actual_http_requests']
    assert not list(directory.glob('*/ths'))
    assert not summary['primary_issuer_terms_verified'] and not summary['independent_factor_fallback_qualified'] and not summary['model_changed']
    assert summary['new_training_runs'] == summary['new_account_replays'] == summary['new_signal_days'] == 0
    assert summary['qualified_win_rate'] is None
    output = dict(status='PASS_OBSERVED_EASTMONEY_DIVIDEND_SOURCE_RECEIPTS_AND_SELECTED_FIELDS',
        verified_at=datetime.now(timezone.utc).isoformat(),verifier_sha256=sha(Path(__file__)),summary_sha256=sha(public / 'summary.json'),
        actual_http_requests=requests,source_tables=4,all_returned_table_rows=sum(r['attempts'][0]['table_rows'] for r in summary['cases']),
        matching_historical_ex_dates=4,observed_live_fallback=False,ths_live_availability_verified=False,
        facts=facts,source_only=True,primary_issuer_terms_verified=False,model_changed=False,qualified_win_rate=None)
    with (public / 'dividend_source_audit.json').open('x') as f:
        json.dump(output,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':verify()
