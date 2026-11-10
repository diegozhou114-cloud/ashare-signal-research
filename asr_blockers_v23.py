"""Non-executable diagnostics for every preregistered remaining asr blocker."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
import json
import re
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_collect_blockers_v23 import checked_spec, PUB
from asr_coverage_v18 import identity
from asr_suspension_v22 import counts

REVIEW = ROOT/'research/asr_v23_reviewed_blockers.json'
SCHEMA = ROOT/'research/asr_v23_output_schema.json'
CONTRACT = 'c2b2137'


def checked_evidence():
    spec = checked_spec()
    original = subprocess.check_output(['git','show',CONTRACT+':research/asr_v23_output_schema.json'],cwd=ROOT)
    if original != SCHEMA.read_bytes(): raise ValueError('Changed diagnostic output contract')
    schema = json.loads(original)
    for p,h in schema['evidence_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed blocker evidence: '+p)
    return spec,json.loads(REVIEW.read_text())


def literal(value):
    # Decimal exponent/trailing zeros are evidence of publication precision.
    if not isinstance(value,str) or not re.fullmatch(r'\d+(?:\.\d+)?',value):
        raise ValueError('Expected a literal published nonnegative decimal')
    return Decimal(value)


def quantity(value):
    if type(value) is not int or value <= 0: raise ValueError('Invalid original quantity')
    return value


def amount_check(field,published,expected,unit):
    if type(unit) is not int or unit <= 0: raise ValueError('Invalid publication unit')
    value = literal(published)
    if not isinstance(expected,Decimal) or not expected.is_finite() or expected < 0:
        raise ValueError('Invalid expected amount')
    half = Decimal(5).scaleb(value.as_tuple().exponent-1)
    residual = value-expected
    return dict(field=field,published_literal=published,unit_shares=unit,
        published_per_share=str(value/unit),expected_publication_unit=str(expected),
        expected_per_share=str(expected/unit),residual_publication_unit=str(residual),
        residual_per_share=str(residual/unit),half_last_unit=str(half),
        half_last_unit_per_share=str(half/unit),within_half_last_unit=abs(residual) <= half)


def tax_diagnostics(terms,rates,held):
    held = quantity(held);unit = terms['unit_shares']
    if type(unit) is not int or unit <= 0: raise ValueError('Invalid publication unit')
    gross = literal(terms['gross']);upfront = literal(rates['upfront'])
    totals = {name:literal(rates[name+'_total']) for name in ['short','medium','long']}
    if not 0 <= upfront <= totals['long'] <= totals['medium'] <= totals['short'] <= 1:
        raise ValueError('Invalid verified tax rates')
    values = dict(gross=gross,upfront_net=gross*(1-upfront),
        short_supplement=gross*(totals['short']-upfront),
        medium_supplement=gross*(totals['medium']-upfront),
        long_supplement=gross*(totals['long']-upfront))
    checks = [amount_check(k,terms[k],values[k],unit) for k in
              ['upfront_net','short_supplement','medium_supplement'] if terms[k] is not None]
    alternate = None
    if terms['short_supplement'] is not None and terms['upfront_net'] is not None:
        alternate = amount_check('short_using_published_net',terms['short_supplement'],
            gross*totals['short']-(gross-literal(terms['upfront_net'])),unit)
    return dict(basis='RATE_DERIVED_ONLY',publication_unit_shares=unit,
        source_supplement_provenance=terms['supplement_provenance'],
        per_share={k:str(v/unit) for k,v in values.items()},
        original_quantity_coefficients={k:str(v/unit*held) for k,v in values.items()},
        published_comparisons=checks,short_using_published_net=alternate,
        published_tax_inconsistent=any(not c['within_half_last_unit'] for c in checks)
            or bool(alternate and not alternate['within_half_last_unit']),
        books_posted=False,actual_tax_debit_cny=None,exact_tax_bill_certified=False)


def share_bounds(held,transfer,unit):
    held = quantity(held)
    if type(unit) is not int or unit <= 0: raise ValueError('Invalid publication unit')
    exact = Decimal(held)*literal(transfer)/unit
    low = int(exact.to_integral_value(rounding=ROUND_FLOOR))
    high = int(exact.to_integral_value(rounding=ROUND_CEILING))
    return dict(published_ratio_per_old_share=str(literal(transfer)/unit),
        theoretical_added_shares=str(exact),residual=str(exact-low),
        added_share_lower=low,added_share_upper=high,
        total_share_lower=held+low,total_share_upper=held+high,
        allocation_basis='PUBLISHED_RATIO_CONTRACT_BOUNDS_ONLY',
        exact_allocated_shares=None,selected_endpoint=None,books_posted=False,
        whole_market_residual_ranking_available=False)


def diagnose(event,rates,held):
    blockers = [];tax = bounds = None
    if event['fee_evidence'] is not None:
        fee = event['fee_evidence']
        if fee['investor_total_fee_verified'] is not True:
            blockers.append('SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED')
        if fee['minimum_verified'] is not True: blockers.append('SH_HISTORICAL_MINIMUM_FEE_UNVERIFIED')
        if fee['issuer_par_cny'] is None: blockers.append('ISSUER_EXPLICIT_PAR_AMOUNT_UNVERIFIED')
    if event['ex_date'] < '2015-09-08':
        tax = tax_diagnostics(event['published_terms'],rates,held)
    if event['symbol'] == 'sz002385':
        bounds = share_bounds(held,event['published_terms']['transfer'],event['published_terms']['unit_shares'])
        if event['exact_account_allocation_verified'] is not True:
            blockers.append('FRACTIONAL_ALLOCATION_UNVERIFIED')
        if tax['published_tax_inconsistent']: blockers.append('PUBLISHED_TAX_AMOUNT_OUTSIDE_REGISTERED_PRECISION')
    if event['symbol'] == 'sh601599':
        if event['credit_date'] is None: blockers.append('MODERN_TRANSFER_EXACT_CREDIT_UNVERIFIED')
        if event['new_share_tax_age_certified'] is not True:
            blockers.append('MODERN_NEW_SHARE_TAX_AGE_UNVERIFIED')
    if not blockers: raise ValueError('No settlement path authorized by v23 diagnostic contract')
    return dict(blockers=blockers,tax_diagnostics=tax,share_bounds=bounds,
        status='REJECTED',rejection_stage='all_blockers',reason=blockers[0],
        settlement_arithmetic_performed=False,books_posted=False,
        qualified_model_win_rate=None,real_brokerage_reconciliation=False)


def overlay(base,cases,targets):
    out = base.copy();positions = {identity(r):i for i,r in enumerate(out.to_dict('records'))}
    allowed = {identity(t) for t in targets};seen = set()
    if len(positions) != len(base) or len(allowed) != len(targets): raise ValueError('Duplicate identity')
    for c in cases:
        key = identity(c)
        if key not in allowed or key not in positions or key in seen: raise ValueError('Unregistered/duplicate case')
        seen.add(key);i = positions[key]
        if out.at[i,'state'] != 'EXPLICIT_REJECTION' or c['status'] != 'REJECTED' or not c['blockers']:
            raise ValueError('Diagnostic cannot promote a coverage state')
        h = dict(version=23,artifact='reports_v3/asr_v23/cases.json',case_id=c['case_id'],mode='cohort',
            state='EXPLICIT_REJECTION',original_status='REJECTED',reason=c['reason'])
        out.at[i,'history_json'] = json.dumps(json.loads(out.at[i,'history_json'])+[h],ensure_ascii=False,separators=(',',':'))
        out.at[i,'current_refs_json'] = json.dumps([h['artifact']+'#'+h['case_id']])
        out.at[i,'current_reasons_json'] = json.dumps(c['blockers'])
    if seen != allowed: raise ValueError('Incomplete diagnostic scope')
    return out


def run():
    spec,review = checked_evidence();events = {(e['symbol'],e['ex_date']):e for e in review['events']};cases = []
    for i,t in enumerate(spec['targets']):
        old = json.loads((ROOT/t['prior_artifact']).read_text())
        prior = next(c for c in old if c['case_id'] == t['prior_case_id'])
        if any(prior[k] != t[k] for k in ['account','batch_id','symbol','ex_date','entry_date','exit_date','original_quantity']):
            raise ValueError('Changed original target identity')
        if prior['status'] != 'REJECTED' or prior['reason'] != t['prior_reason']: raise ValueError('Changed original refusal')
        case = deepcopy(prior)
        case['prior_refusal'] = {k:case.pop(k) for k in ['status','rejection_stage','reason']}
        case.update(t);case.update(case_id='target_'+str(i))
        event = events[(t['symbol'],t['ex_date'])]
        case['frozen_event'] = event['legacy_event']
        case.update(diagnose(event,review['legacy_rates'],t['original_quantity']));cases.append(case)
    dump(PUB/'cases.json',cases)
    coverage = overlay(pd.read_csv(ROOT/'reports_v3/asr_v22/coverage.csv'),cases,spec['targets'])
    coverage.to_csv(PUB/'coverage.csv',index=False)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',generated_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='33b2e4b',output_contract_commit=CONTRACT,target_count=len(cases),event_count=len(events),
        case_counts=dict(Counter(c['status'] for c in cases)),blocker_association_counts=dict(Counter(b for c in cases for b in c['blockers'])),
        coverage=counts(coverage),coverage_by_model={m:counts(g) for m,g in coverage.groupby('model')},
        source_history_references=sum(len(json.loads(h)) for h in coverage.history_json),
        new_settlement_passes=0,diagnostic_tax_coefficient_cases=sum(c['tax_diagnostics'] is not None for c in cases),
        fractional_contract_bound_cases=sum(c['share_bounds'] is not None for c in cases),
        published_tax_conflict_cases=sum(bool(c['tax_diagnostics'] and c['tax_diagnostics']['published_tax_inconsistent']) for c in cases),
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,strict_pit_complete=False,original_overdue_batches_closed=0,live_trading_approved=False,
        settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,
        network_requests=len(json.loads((PUB/'http_manifest.json').read_text())),external_review='NOT_USED_USER_REQUEST',
        review_sha256=sha(REVIEW),output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'cases.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
