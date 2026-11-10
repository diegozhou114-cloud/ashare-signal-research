"""Offline audit from literal primary sources and original full-component CSVs."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import json
import re
import subprocess

import pandas as pd
from bs4 import BeautifulSoup
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_cash_v14 import component_for

D = Decimal
PUB = ROOT/'reports_v3/asr_v23'


def load(p): return json.loads((ROOT/p).read_text())


def normalized(text): return re.sub(r'\s+','',text)


def match(text,pattern):
    found = re.search(pattern,text);assert found,pattern
    return found.group(1)


def initial_net389(text):
    # The first unqualified occurrence on page1 is gross, not the initial net.
    return match(text,r'先按5%税率代扣个人所得税，每股派发现金红利([\d.]+)元')


def adjusted_transfer385(text):
    # The document also quotes the superseded10-for10 proposal before adjustment.
    return match(text,r'同时，以资本公积金向全体股东每10股转增([\d.]+)股')


def original_metadata(raw_literal,legacy_parsed,stored_literal):
    # Frozen v14-v22 strings came from pandas' default CSV float parser.
    # Reproduce that serialization exactly; never widen the tax/money tolerance.
    assert D(str(legacy_parsed)) == D(stored_literal)
    return D(raw_literal)-D(stored_literal)


def check_comparison(actual,field,published,expected,unit):
    precision = len(published.partition('.')[2])
    half = D(1)/(D(10)**precision*2);residual = D(published)-expected
    assert actual['field'] == field and actual['published_literal'] == published and actual['unit_shares'] == unit
    expected_numbers = dict(published_per_share=D(published)/unit,expected_publication_unit=expected,
        expected_per_share=expected/unit,residual_publication_unit=residual,residual_per_share=residual/unit,
        half_last_unit=half,half_last_unit_per_share=half/unit)
    assert set(actual) == set(expected_numbers)|{'field','published_literal','unit_shares','within_half_last_unit'}
    for key,value in expected_numbers.items(): assert D(actual[key]) == value,(key,actual[key],value)
    assert actual['within_half_last_unit'] is (abs(residual) <= half)
    return len(expected_numbers)


def check_tax(actual,terms,q):
    unit = terms['unit_shares'];gross = D(terms['gross'])
    # Independently use the tax85 25%-inclusion x20% rule, plus20/10/5 totals.
    expected = dict(gross=gross,upfront_net=gross*(1-D('.25')*D('.20')),
        short_supplement=gross*(D('.20')-D('.25')*D('.20')),
        medium_supplement=gross*(D('.50')*D('.20')-D('.25')*D('.20')),long_supplement=D(0))
    assert actual['basis'] == 'RATE_DERIVED_ONLY' and actual['publication_unit_shares'] == unit
    assert actual['source_supplement_provenance'] == terms['supplement_provenance']
    assert set(actual['per_share']) == set(actual['original_quantity_coefficients']) == set(expected)
    count = 0
    for key,value in expected.items():
        assert D(actual['per_share'][key]) == value/unit
        assert D(actual['original_quantity_coefficients'][key]) == value*q/unit
        count += 2
    names = [k for k in ['upfront_net','short_supplement','medium_supplement'] if terms[k] is not None]
    assert len(actual['published_comparisons']) == len(names)
    for row,key in zip(actual['published_comparisons'],names):
        count += check_comparison(row,key,terms[key],expected[key],unit)
    alternate = actual['short_using_published_net']
    if terms['short_supplement'] is None:
        assert alternate is None
    else:
        count += check_comparison(alternate,'short_using_published_net',terms['short_supplement'],
            gross/5-(gross-D(terms['upfront_net'])),unit)
    inconsistent = any(not r['within_half_last_unit'] for r in actual['published_comparisons']) or bool(alternate and not alternate['within_half_last_unit'])
    assert actual['published_tax_inconsistent'] is inconsistent
    assert actual['books_posted'] is False and actual['actual_tax_debit_cny'] is None and actual['exact_tax_bill_certified'] is False
    return count


def check_bounds(actual,terms,q):
    ratio = D(terms['transfer'])/terms['unit_shares'];entitled = q*ratio
    low = int(entitled);high = low+int(entitled != low)
    for key,value in dict(published_ratio_per_old_share=ratio,theoretical_added_shares=entitled,residual=entitled-low).items():
        assert D(actual[key]) == value
    assert (actual['added_share_lower'],actual['added_share_upper'],actual['total_share_lower'],actual['total_share_upper']) == (low,high,q+low,q+high)
    assert actual['allocation_basis'] == 'PUBLISHED_RATIO_CONTRACT_BOUNDS_ONLY'
    assert actual['exact_allocated_shares'] is actual['selected_endpoint'] is None
    assert actual['books_posted'] is actual['whole_market_residual_ranking_available'] is False
    return 7


def audit():
    sp = ROOT/'research/asr_v23_remaining_blockers.json';schema_path = ROOT/'research/asr_v23_output_schema.json'
    assert sp.read_bytes() == subprocess.check_output(['git','show','33b2e4b:research/asr_v23_remaining_blockers.json'],cwd=ROOT)
    assert schema_path.read_bytes() == subprocess.check_output(['git','show','c2b2137:research/asr_v23_output_schema.json'],cwd=ROOT)
    spec = load(str(sp.relative_to(ROOT)));schema = load(str(schema_path.relative_to(ROOT)))
    for group in [spec['frozen_sha256'],schema['evidence_sha256']]:
        for p,h in group.items(): assert sha(ROOT/p) == h,p
    review = load('research/asr_v23_reviewed_blockers.json');texts = {};quotes = 0
    for s in review['sources']:
        assert sha(ROOT/s['file']) == s['sha256'] and s['primary'] is True
        pages = [normalized(p.extract_text() or '') for p in PdfReader(ROOT/s['file']).pages] if s['kind'] == 'pdf' else [normalized(BeautifulSoup((ROOT/s['file']).read_bytes(),'html.parser').get_text('',strip=True))]
        texts[s['source_id']] = ''.join(pages)
        for proof in s['proofs']:
            assert normalized(proof['quote']) in pages[(proof['page'] or 1)-1];quotes += 1
    for v in review['visual_pages']:
        assert v['reviewed'] and sha(ROOT/v['file']) == v['source_sha256'] and sha(ROOT/v['image']) == v['image_sha256']
    assert '证券公司收取并留存的上海市场A股交易过户费，同比例下调20%' in texts['fee2012']
    assert '中国证券登记结算公司收取的A股交易过户费' in texts['fee2015']
    assert '暂按25%计入应纳税所得额' in texts['tax85'] and '统一适用20%的税率' in texts['tax85']
    assert '2013年1月1日起施行' in texts['tax85']
    assert review['legacy_rates'] == dict(upfront='0.05',short_total='0.20',medium_total='0.10',long_total='0.05',source_ids=['tax85','sh600389','sh600270'])
    events = {(e['symbol'],e['ex_date']):e for e in review['events']}
    for e in events.values():
        s=e['symbol'];text=texts[s];t=e['published_terms'];legacy=e['legacy_event']
        if s == 'sz002385':
            patterns = dict(gross=r'每10股派([\d.]+)元人民币现金',upfront_net=r'先按每10股派([\d.]+)元',
                short_supplement=r'1个月（含1个月）以内，每10股补缴税款([\d.]+)元',
                medium_supplement=r'1年（含1年）的，每10股补缴税款([\d.]+)元')
            assert t['transfer'] == adjusted_transfer385(text)
            assert t['unit_shares'] == 10
            assert '按小数点后尾数由大到小排序' in text and '系统随机排序派发' in text
            assert e['credit_date'] == e['first_trading_date'] == legacy['credit_date'] == '2013-05-28'
            assert (e['announced_pre_shares'],e['announced_new_shares'],e['announced_post_shares']) == (802425600,801599984,1604025584)
        elif s == 'sh600389':
            patterns = dict(gross=r'每股税前红利金额：([\d.]+)元')
            assert t['upfront_net'] == initial_net389(text)
            assert t['unit_shares'] == 1 and t['short_supplement'] is t['medium_supplement'] is None
            assert legacy['announced_short_supplement_per_old_share'] is None
        elif s == 'sh600270':
            patterns = dict(gross=r'每股现金红利（扣税前）：([\d.]+)元',upfront_net=r'每股现金红利（扣税后）：([\d.]+)元')
            assert t['unit_shares'] == 1 and t['short_supplement'] is t['medium_supplement'] is None
            # Preserve the old derived-as-announced field without repeating that label.
            assert legacy['announced_short_supplement_per_old_share'] == '.03'
            assert '以人民币标明面值' in texts['charter270']
        else:
            assert s == 'sh601599';patterns = dict(gross=r'每股派发现金红利：人民币([\d.]+)元',transfer=r'每股转增股本：([\d.]+)股')
            assert e['credit_date'] is legacy['credit_date'] is None and e['first_trading_date'] == '2016-06-13'
            assert not e['new_share_tax_age_certified'] and e['capital_premium_transfer_tax_exempt']
        for key,pattern in patterns.items(): assert t[key] == match(text,pattern),(s,key)
        assert D(t['gross'])/t['unit_shares'] == D(legacy['cash_per_share'])
        assert D(t['transfer'])/t['unit_shares'] == D(legacy['transfer_per_share'])
        if e['fee_evidence'] is not None:
            assert e['fee_evidence'] == dict(csdc_own_fee_source_ids=['fee2012','fee2015'],investor_total_fee_verified=False,minimum_verified=False,issuer_par_cny=None)
    cases = load('reports_v3/asr_v23/cases.json');summary = load('reports_v3/asr_v23/summary.json')
    assert len(cases) == len(spec['targets']) == 15 and len(events) == 4
    base = pd.read_csv(ROOT/'reports_v3/asr_v22/coverage.csv').fillna('');coverage = pd.read_csv(PUB/'coverage.csv').fillna('');keys=['account','batch_id','symbol','ex_date']
    before=base.set_index(keys);after=coverage.set_index(keys)
    assert before.index.is_unique and after.index.is_unique and list(before.index) == list(after.index) and len(before) == 2038
    selected = {(t['account'],t['batch_id'],t['symbol'],t['ex_date']) for t in spec['targets']}
    all_asr_rejections = {key for key,row in before.iterrows() if row.model == 'asr' and row.state == 'EXPLICIT_REJECTION'}
    assert len(all_asr_rejections) == 12 and all_asr_rejections == {k for k in selected if k[0].startswith('asr__')}
    assert selected == {key for key in before.index if (key[2],key[3]) in events}
    accounts={};frames={};checks=[];all_blockers=[];numeric=0;original_orders=0;component_batches=0;metadata_residuals=[]
    manifest=load('data_research/asr_v8/manifest.json')
    for i,(target,case) in enumerate(zip(spec['targets'],cases)):
        assert all(case[k] == v for k,v in target.items()) and case['case_id'] == 'target_'+str(i)
        prior=next(c for c in load(target['prior_artifact']) if c['case_id'] == target['prior_case_id'])
        for key,value in prior.items():
            if key not in ['status','rejection_stage','reason','case_id']: assert case[key] == value,key
        assert case['prior_refusal'] == {k:prior[k] for k in ['status','rejection_stage','reason']}
        e=events[(target['symbol'],target['ex_date'])];assert case['frozen_event'] == e['legacy_event']
        assert case['initial_cash_cny'] == 200000 and case['slippage_bps'] == int(target['account'].split('__')[1].replace('bps',''))
        assert case['status'] == 'REJECTED' and case['rejection_stage'] == 'all_blockers'
        assert not case['settlement_arithmetic_performed'] and not case['books_posted'] and case['qualified_model_win_rate'] is None and not case['real_brokerage_reconciliation']
        assert not any(k in case for k in ['snapshots','receipts','execution_orders','economic_pnl_cny','conditional_economic_pnl_cny'])
        a,s=target['account'],target['symbol']
        if a not in accounts:
            accounts[a] = [pd.read_csv(ROOT/'data_research/asr_v11'/(a+'__'+k+'.csv'),dtype=str).fillna('') for k in ['batches','orders']]
            accounts[a].append(pd.read_csv(ROOT/'data_research/asr_v11'/(a+'__orders.csv')))
        batches,orders,parsed=accounts[a];typed=batches.copy();typed['batch_id']=typed.batch_id.map(int);typed['exit_date']=typed.exit_date.replace('',float('nan'))
        assert case['batch_ids'] == component_for(typed[typed.symbol.eq(s)],target['batch_id'],spec['evidence_cutoff'])
        os=orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1).isin(case['batch_ids'])&orders.filled_qty.map(D).gt(0)]
        assert len(os) == len(case['orders']);original_orders += len(os);component_batches += len(case['batch_ids'])
        bought={int(D(row.batch_id)):int(D(row.filled_qty)) for row in os.itertuples() if row.side == 'buy'}
        for (idx,o),actual in zip(os.iterrows(),case['orders']):
            assert o.status == 'filled' and o.symbol == s
            assert (idx,o.date,o.symbol,o.side,bought[int(D(o.batch_id))],int(D(o.batch_id))) == tuple(actual[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            for field,output in [('filled_qty','original_filled_qty'),('requested_qty','original_requested_qty'),('raw_price','original_raw_price'),('execution_price','original_execution_price'),('notional','original_notional'),('commission','original_commission'),('transfer_fee','original_transfer_fee'),('stamp_tax','original_stamp_tax')]:
                residual=original_metadata(o[field],parsed.loc[idx,field],actual[output])
                if residual:
                    metadata_residuals.append(dict(case_id=case['case_id'],source_order_row=idx,field=field,
                        raw_csv_literal=o[field],frozen_legacy_literal=actual[output],
                        raw_minus_frozen=str(residual),legacy_float_serialization_verified=True))
        assert bought[target['batch_id']] == target['original_quantity']
        if s not in frames:
            item=next(x for x in manifest['results'] if x['symbol'] == s)
            for receipt in [item['bars']]+item['receipts']: assert sha(ROOT/'data_research/asr_v8'/receipt['file']) == receipt['sha256']
            frame=pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']);frame['date']=frame.date.dt.strftime('%Y-%m-%d');frames[s]=frame.set_index('date')
        for o in case['orders']:
            bar=frames[s].loc[o['date']];assert D(str(bar.raw_open)) == D(o['original_raw_price']) > 0
            assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
        blockers=[]
        if s in ['sh600270','sh600389']:
            blockers += ['SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED','SH_HISTORICAL_MINIMUM_FEE_UNVERIFIED','ISSUER_EXPLICIT_PAR_AMOUNT_UNVERIFIED']
        values=0
        if s != 'sh601599': values += check_tax(case['tax_diagnostics'],e['published_terms'],target['original_quantity'])
        else: assert case['tax_diagnostics'] is None
        if s == 'sz002385':
            values += check_bounds(case['share_bounds'],e['published_terms'],target['original_quantity'])
            assert case['tax_diagnostics']['published_tax_inconsistent']
            blockers += ['FRACTIONAL_ALLOCATION_UNVERIFIED','PUBLISHED_TAX_AMOUNT_OUTSIDE_REGISTERED_PRECISION']
        else: assert case['share_bounds'] is None
        if s == 'sh601599': blockers += ['MODERN_TRANSFER_EXACT_CREDIT_UNVERIFIED','MODERN_NEW_SHARE_TAX_AGE_UNVERIFIED']
        assert case['blockers'] == blockers and case['reason'] == blockers[0];all_blockers += blockers;numeric += values
        checks.append(dict(case_id=case['case_id'],account=a,symbol=s,component_batches=case['batch_ids'],original_orders=len(os),diagnostic_numbers_checked=values,blockers=blockers,books_posted=False))
        key=tuple(target[k] for k in keys);b,c=before.loc[key],after.loc[key]
        for col in before.columns:
            if col not in ['history_json','current_refs_json','current_reasons_json']: assert b[col] == c[col]
        h=dict(version=23,artifact='reports_v3/asr_v23/cases.json',case_id=case['case_id'],mode='cohort',state='EXPLICIT_REJECTION',original_status='REJECTED',reason=blockers[0])
        assert json.loads(c.history_json) == json.loads(b.history_json)+[h]
        assert json.loads(c.current_refs_json) == [h['artifact']+'#'+h['case_id']] and json.loads(c.current_reasons_json) == blockers
    for key in before.index:
        if key not in selected: assert before.loc[key].equals(after.loc[key])
    old_summary=load('reports_v3/asr_v22/summary.json')
    assert summary['coverage'] == old_summary['coverage'] and summary['coverage_by_model'] == old_summary['coverage_by_model']
    assert summary['source_history_references'] == sum(len(json.loads(x)) for x in coverage.history_json) == 347
    assert summary['case_counts'] == {'REJECTED':15} and summary['blocker_association_counts'] == dict(Counter(all_blockers))
    assert summary['diagnostic_tax_coefficient_cases'] == 12 and summary['fractional_contract_bound_cases'] == summary['published_tax_conflict_cases'] == 3
    assert summary['status'] == 'PAPER_ONLY_BLOCKED' and summary['qualified_win_rate'] is None and summary['new_settlement_passes'] == 0
    for key in ['win_rate_improvement_proven','model_retrained','new_market_backtest','complete_event_coverage','strict_pit_complete','live_trading_approved','settlement_arithmetic_verification_performed']: assert summary[key] is False
    assert summary['settlement_arithmetic_error_cny'] is None and summary['original_overdue_batches_closed'] == 0
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h
    http=load('reports_v3/asr_v23/http_manifest.json');assert len(http) == summary['network_requests'] == schema['network_requests'] == 24
    assert len(http) <= spec['collection']['maximum_requests']
    for receipt in http:
        if 'file' in receipt: assert sha(ROOT/receipt['file']) == receipt['sha256']
    tests=load('reports_v3/asr_v23/test_results.json');assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'diagnostic_checks.json',dict(cases=checks,original_metadata_residuals=metadata_residuals))
    result=dict(name='asr',status='PASS_DIAGNOSTIC_AUDIT_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        targets=15,asr_targets=12,matching_ridge_controls=3,events=4,new_settlement_passes=0,
        original_component_batches_checked=component_batches,original_order_rows_checked=original_orders,
        original_metadata_serialization_residual_fields=len(metadata_residuals),
        original_metadata_max_absolute_residual=str(max([abs(D(x['raw_minus_frozen'])) for x in metadata_residuals],default=D(0))),
        diagnostic_numbers_checked=numeric,diagnostic_arithmetic_error_exact='0',
        settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,
        frozen_files=len(spec['frozen_sha256']),additional_frozen_evidence=len(schema['evidence_sha256']),
        reviewed_sources=len(review['sources']),verified_quotes=quotes,visual_pages=len(review['visual_pages']),
        coverage_rows_checked=2038,untouched_coverage_rows=2023,preserved_reference_scenarios=6,regression_tests=tests['tests_run'],
        network_requests=len(http),audit_network_requests=0,qualified_win_rate=None,external_review='NOT_USED_USER_REQUEST',
        source_sha256={p:sha(ROOT/p) for p in ['asr_blockers_v23.py','asr_collect_blockers_v23.py','audit_asr_blockers_v23.py','test_blockers_v23.py','test_blockers_release_v23.py']},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [sp,schema_path,ROOT/'research/asr_v23_reviewed_blockers.json']+sorted(PUB.glob('*.json'))+[PUB/'coverage.csv'] if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
