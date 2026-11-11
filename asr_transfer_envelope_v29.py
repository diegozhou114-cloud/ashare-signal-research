"""Fixed-exposure transfer scenarios; unknown custody and tax age stay unknown."""
from collections import Counter
from copy import deepcopy
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
import gzip
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, sha
from asr_cash_v14 import eligible_events, physical_orders, connected_components
from asr_fee_scenarios_v28 import disclosed_fees, write_new
from asr_suspension_v22 import check_execution, reference_schedule
from cash_settlement import number, money
from holding_tax_v20 import HoldingCashLedger, regime_for

SPEC = ROOT/'research/asr_v29_transfer_envelope.json'
PUB = ROOT/'reports_v3/asr_v29'
REGISTRATION = 'f83b202'
PASS = 'PASS_CONDITIONAL_TRANSFER_RESEARCH_SCENARIO'


def checked_spec():
    original = subprocess.check_output(['git', 'show', REGISTRATION+':'+str(SPEC.relative_to(ROOT))], cwd=ROOT)
    if SPEC.read_bytes() != original:
        raise ValueError('Changed preregistration')
    spec = json.loads(original)
    for file, digest in spec['frozen_sha256'].items():
        if sha(ROOT/file) != digest:
            raise ValueError('Changed frozen input: '+file)
    return spec


def checked_review():
    review = json.loads((PUB/'source_review.json').read_text())
    pack = json.loads((PUB/'visual_pack.json').read_text())
    for item in pack:
        if sha(ROOT/item['source']['file']) != item['source']['sha256'] or not item['all_pages_visually_reviewed']:
            raise ValueError('Changed/unreviewed primary source')
        for page in item['pages']:
            if sha(ROOT/page['image_file']) != page['image_sha256']:
                raise ValueError('Changed visual page')
    for contract in review['event_contracts']:
        item = next(i for i in pack if i['source']['source_id'] == contract['symbol'])
        for p in contract['proofs']:
            raw = item['pages'][p['page']-1]['text']
            if (p['source_sha256'] != item['source']['sha256'] or p['source_file'] != item['source']['file']
                    or raw[p['start']:p['end']] != p['quote'] or not p['quote']):
                raise ValueError('Changed literal proof')
    return review


def verify_original_component(case):
    batches, orders = [pd.read_csv(ROOT/'data_research/asr_v11'/(case['account']+'__'+kind+'.csv')) for kind in ['batches', 'orders']]
    orders = orders.assign(source_order_row=range(len(orders)))
    component = next(g for g in connected_components(batches[batches.symbol.eq(case['symbol'])], '2026-10-23')
                     if case['batch_id'] in [b['batch_id'] for b in g])
    if [int(b['batch_id']) for b in component] != case['batch_ids'] or physical_orders(component, orders) != case['orders']:
        raise ValueError('Changed original complete order component')


def scenario_branches(case, policy):
    q = number(case['original_quantity'])*number(case['frozen_event']['transfer_per_share'])
    allocations = [('EXACT', int(q))] if q == int(q) else [
        ('FLOOR', int(q.to_integral_value(rounding=ROUND_FLOOR))),
        ('CEIL', int(q.to_integral_value(rounding=ROUND_CEILING)))]
    taxes = ['MODERN_NATURAL_PERIOD'] if regime_for(case['record_date']) == 'modern' else ['ANNOUNCED_LITERAL', 'RATE_DERIVED']
    return [dict(allocation=a, added_quantity=n, tax_basis=t, fee_multiplier=m)
            for a, n in allocations for t in taxes for m in policy['broker_fee_multipliers']]


def modern_transfer_event(case, review):
    event = deepcopy(case['frozen_event'])
    contract = next(c for c in review['event_contracts'] if (c['symbol'], c['ex_date']) == (event['symbol'], event['ex_date']))
    if contract['capital_transfer_tax_exempt'] is not True:
        raise ValueError('CAPITAL_TRANSFER_TAX_SOURCE_UNVERIFIED')
    # Narrow issuer-specific contract; no inference from the cash net amount.
    if (event['symbol'] != 'sh601599' or event['announcement_date'] != '2016-06-02'
            or event['record_date'] != '2016-06-07' or event['ex_date'] != '2016-06-08'
            or event['pay_date'] != '2016-06-08' or event['first_trading_date'] != '2016-06-13'
            or event['credit_date'] is not None or event['primary_verified'] is not True
            or event['primary_sha256'] != contract['proofs'][0]['source_sha256']
            or event['tax_conflict'] is not False or number(event['cash_per_share']) != Decimal('.1')
            or number(event['bonus_per_share']) != 0 or number(event['transfer_per_share']) != 1):
        raise ValueError('Unsupported/unreviewed modern transfer contract')
    # A separate cash component preserves the source event's original transfer ratio.
    cash = deepcopy(event)
    cash.update(event_id=event['event_id']+'__cash_component', transfer_per_share='0', bonus_per_share='0')
    return event, cash


def snapshot(ledger, mark, symbol, receivable_shares):
    physical = ledger.quantities(ledger.physical_lots)
    q = physical.get(symbol, 0)
    reserve = ledger.tax_reserve()
    dividend = sum((c['net_cash'] for c in ledger.claims if c['active'] and not c['paid']), Decimal(0))
    ref = number(mark['reference_price'])
    ref_stock, ref_claim = money(q*ref), money(receivable_shares*ref)
    missing = mark['observed_raw_close'] is None
    stock = None if q and missing else money(q*number(mark['observed_raw_close'])) if q else money(0)
    claim = None if receivable_shares and missing else money(receivable_shares*number(mark['observed_raw_close'])) if receivable_shares else money(0)
    nav = None if stock is None or claim is None else money(ledger.cash+stock+claim+dividend-reserve)
    return dict(date=str(ledger.day.date()), cash=str(ledger.cash), available_cash=str(ledger.available_cash()),
        physical_shares=physical, tax_shares=ledger.quantities(ledger.tax_lots),
        share_receivable_quantity=receivable_shares, share_receivable_spendable=False,
        stock_value=None if stock is None else str(stock), share_receivable_value_cny=None if claim is None else str(claim),
        dividend_receivable=str(dividend), dividend_tax_reserve=str(reserve),
        locked_tax=str(sum((c['locked_tax'] for c in ledger.claims), Decimal(0))),
        nav_cny=None if nav is None else str(nav), reference_stock_value_cny=str(ref_stock),
        reference_share_receivable_value_cny=str(ref_claim), reference_nav_cny=str(money(ledger.cash+ref_stock+ref_claim+dividend-reserve)),
        reference_mark=mark, reference_mark_enables_execution=False, reference_mark_in_available_cash=False,
        new_share_tax_acquisition_date=None, new_share_tax_age_certified=False, actual_broker_tax_debits_verified=False,
        theoretical_held_mark=bool(missing and (q or receivable_shares)), real_brokerage_reconciliation=False)


def replay(case, bars, calendar, catalog, review, spec, branch, interval, status, missing):
    verify_original_component(case)
    event, cash_component = modern_transfer_event(case, review)
    orders = deepcopy(case['orders'])
    if (len(orders) != 2 or [o['side'] for o in orders] != ['buy', 'sell']
            or not orders[0]['date'] <= event['record_date'] < event['ex_date'] <= orders[1]['date']):
        raise ValueError('Unsupported complete transfer component')
    if branch not in scenario_branches(case, spec['scenarios']['fee_policy']):
        raise ValueError('Unregistered allocation/tax/fee branch')
    # Includes the whole component. Catalog is an observed lower bound, never proof
    # that undiscovered events do not exist; unknown new-share tax age stays null.
    if eligible_events(orders, catalog, {(event['symbol'], event['ex_date']): event}) != [event]:
        raise ValueError('Missing/additional entitlement requiring unknown new-share tax age')
    end = max(orders[-1]['date'], event['pay_date'])
    sessions = calendar[(calendar >= orders[0]['date']) & (calendar <= end)]
    if sessions.strftime('%Y-%m-%d').tolist() != case['sessions']:
        raise ValueError('Incomplete original sessions')
    frame = bars.set_index('date')
    check_execution(orders, frame, status, interval, sessions)
    marks = reference_schedule(frame, sessions, event, interval, status, missing)
    if marks != case['reference_schedule']:
        raise ValueError('Changed original reference schedule')
    available = max(event['first_trading_date'], event.get('credit_date') or event['first_trading_date'])
    if pd.Timestamp(available) not in sessions or orders[-1]['date'] <= available:
        raise ValueError('Transferred shares unavailable at original sale')
    q = orders[0]['quantity'];added = branch['added_quantity']
    if q != case['original_quantity'] or added != q:
        raise ValueError('Unsupported original entitlement/allocation')
    actual = deepcopy(orders);actual[1]['quantity'] += added
    ledger = HoldingCashLedger(spec['research_capital_cny'], sessions, [cash_component])
    snapshots, fees = [], [];credited = False
    for day, mark in zip(sessions, marks):
        ledger.on_open(day)
        for o in actual:
            if o['date'] != str(day.date()):
                continue
            sign = 1 if o['side'] == 'buy' else -1
            price = number(frame.loc[day, 'raw_open'])*(1+sign*number(case['slippage_bps'])/10000)
            fee = disclosed_fees(o['quantity'], price, o['side'], spec['scenarios']['fee_policy'], branch['fee_multiplier'])
            getattr(ledger, o['side'])(o['symbol'], o['quantity'], price, fee['total'])
            fees.append(dict(date=o['date'], side=o['side'], quantity=o['quantity'], price=str(price), **fee))
        ledger.on_close()
        if str(day.date()) == available:
            if ledger.quantities(ledger.physical_lots).get(event['symbol']) != q or len(ledger.claims) != 1:
                raise ValueError('Original record entitlement position differs')
            ledger.physical_lots.append(dict(symbol=event['symbol'], acquired=day, quantity=added))
            ledger.tax_lots.append(dict(id=len(ledger.tax_lots), symbol=event['symbol'], acquired=None, quantity=added))
            ledger._record('conditional_transfer_close', symbol=event['symbol'], quantity=added,
                availability_is_research_assumption=True, exact_credit_date_verified=False, new_share_tax_acquisition_date=None)
            credited = True
        claim_shares = added if str(day.date()) >= event['ex_date'] and not credited else 0
        snapshots.append(snapshot(ledger, mark, event['symbol'], claim_shares))
    if not credited or any(ledger.quantities(ledger.physical_lots).values()) or any(c['remaining_qty'] or not c['paid'] for c in ledger.claims):
        raise ValueError('Unsettled full component')
    if any(c['lot_id'] == 1 for c in ledger.claims) or ledger.tax_lots[1]['acquired'] is not None:
        raise AssertionError('Invented/used new-share tax age')
    final = snapshots[-1]
    if money(spec['research_capital_cny']+sum((number(r['cash_delta']) for r in ledger.receipts), Decimal(0))) != number(final['cash']):
        raise AssertionError('Cash mismatch')
    return dict(case_id=case['case_id'], account=case['account'], symbol=case['symbol'], batch_id=case['batch_id'],
        status=PASS, **branch, original_blockers=case['blockers'], original_orders=orders, execution_orders=actual,
        source_event=event, cash_component=cash_component, fee_policy=spec['scenarios']['fee_policy'],
        share_available_after_close=available, exact_credit_date_verified=False, new_share_tax_acquisition_date=None,
        new_share_tax_age_used=False, observed_catalog_event_count=1, complete_event_coverage=False,
        snapshots=snapshots, fees=fees, receipts=ledger.receipts, tax_disposals=ledger.tax_disposals,
        final_tax_lots=[dict(l, acquired=None if l['acquired'] is None else str(l['acquired'].date())) for l in ledger.tax_lots],
        final_snapshot=final, economic_pnl_cny=str(money(number(final['nav_cny'])-spec['research_capital_cny'])),
        qualified_win_rate=None, full_strategy_replay_qualified=False, real_brokerage_reconciliation=False,
        historical_fee_verified=False, account_allocation_verified=False)


def load_inputs():
    old = json.loads((ROOT/'reports_v3/asr_v23/cases.json').read_text())
    calendar = pd.DatetimeIndex(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    entry = next(r for r in manifest['results'] if r['symbol'] == 'sh601599')
    bars = pd.read_parquet(ROOT/'data_research/asr_v8'/entry['bars']['file'])
    bars['date'] = pd.to_datetime(bars.date)
    receipt = next(r for r in entry['receipts'] if r['file'].endswith('/status.json.gz'))
    flags = json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()))
    if flags['error_code'] != '0' or flags['symbol'] != 'sh601599':
        raise ValueError('Invalid frozen provider status')
    rows = [dict(zip(flags['fields'], row)) for row in flags['rows']]
    status = {r['date']:r for r in rows}
    if len(status) != len(rows):
        raise ValueError('Duplicate frozen provider status')
    interval = next(r for r in json.loads((ROOT/'research/asr_v22_reviewed_suspension.json').read_text())['intervals'] if r['symbol'] == 'sh601599')
    missing = json.loads((ROOT/'research/asr_v22_suspension_marks.json').read_text())['missing_holding_dates']['sh601599']
    return old, bars, calendar, catalog[catalog.symbol.eq('sh601599')], interval, status, missing


def run():
    spec = checked_spec();review = checked_review()
    old, bars, calendar, catalog, interval, status, missing = load_inputs()
    selected = [c for c in old if c['case_id'] in spec['share_case_ids']]
    if [c['case_id'] for c in old] != spec['all_case_ids'] or [c['case_id'] for c in selected] != spec['share_case_ids']:
        raise ValueError('Changed registered target scope')
    results = []
    for case in selected:
        verify_original_component(case)
        for branch in scenario_branches(case, spec['scenarios']['fee_policy']):
            ident = case['case_id']+'__'+branch['allocation']+'__'+branch['tax_basis']+'__fee_x'+branch['fee_multiplier']
            try:
                result = replay(case, bars, calendar, catalog, review, spec, branch, interval, status, missing)
            except ValueError as exc:
                result = dict(case_id=case['case_id'], account=case['account'], symbol=case['symbol'], batch_id=case['batch_id'],
                    **branch, status='REJECTED', reason=str(exc), original_blockers=case['blockers'], original_orders=case['orders'],
                    source_event=case['frozen_event'], books_posted=False, economic_pnl_cny=None,
                    qualified_win_rate=None, real_brokerage_reconciliation=False)
            result['scenario_id'] = ident;results.append(result)
    if len(results) != spec['scenarios']['count']:
        raise AssertionError('Missing scenario branches')
    prior = json.loads((ROOT/'reports_v3/asr_v28/cases.json').read_text())
    dispositions = [dict(case_id=c['case_id'], account=c['account'], symbol=c['symbol'], batch_id=c['batch_id'],
        original_status=c['status'], original_blockers=c['blockers'],
        prior_v28_scenarios=[r['scenario_id'] for r in prior if r['case_id'] == c['case_id']],
        v29_scenarios=[r['scenario_id'] for r in results if r['case_id'] == c['case_id']],
        full_strategy_replay_qualified=False, custody_certified=False) for c in old]
    passed = [r for r in results if r['status'] == PASS]
    sensitivity = []
    for case in selected:
        rows = [r for r in passed if r['case_id'] == case['case_id']]
        if not rows:
            continue
        base = rows[0];row = dict(case_id=case['case_id'], account=case['account'], symbol=case['symbol'])
        for r in rows:
            extra = sum(number(f['total']) for f in r['fees'])-sum(number(f['total']) for f in base['fees'])
            if number(base['economic_pnl_cny'])-number(r['economic_pnl_cny']) != extra:
                raise AssertionError('Fee sensitivity mismatch')
            row['pnl_fee_x'+r['fee_multiplier']] = r['economic_pnl_cny']
        sensitivity.append(row)
    summary = dict(name='asr', phase=spec['phase'], preregistration_commit=REGISTRATION, status='PAPER_ONLY_BLOCKED',
        full_scope_associations=2038, full_scope_events=662, original_targets_retained=15, transfer_targets=6,
        scenario_count=len(results), scenario_status_counts=dict(Counter(r['status'] for r in results)),
        rejection_reasons=dict(Counter(r['reason'] for r in results if r['status'] == 'REJECTED')),
        independent_issuer_events_replayed=len({r['symbol'] for r in passed}),
        daily_snapshots=sum(len(r['snapshots']) for r in passed), receipt_count=sum(len(r['receipts']) for r in passed),
        missing_observed_nav_snapshots=sum(s['nav_cny'] is None for r in passed for s in r['snapshots']),
        unique_missing_observed_dates=len({s['date'] for r in passed for s in r['snapshots'] if s['nav_cny'] is None}),
        old_coverage_unchanged=True, old_strict_gate_unchanged=True, source_review_progress_unchanged=True,
        new_custody_settlement_passes=0, new_historical_fee_certifications=0, original_overdue_batches_closed=0,
        new_share_tax_age_certifications=0, model_retrained=False, new_market_backtest=False, qualified_win_rate=None,
        live_trading_approved=False, real_brokerage_reconciliation=False, real_settlement_error_cny=None,
        independent_arithmetic_performed=False, independent_arithmetic_error_cny=None, network_requests=0,
        external_review='NOT_USED_USER_REQUEST')
    for name, value in [('cases.json',results), ('dispositions.json',dispositions), ('summary.json',summary)]:
        write_new(PUB/name, value)
    with (PUB/'fee_sensitivity.csv').open('x') as handle:
        pd.DataFrame(sensitivity).to_csv(handle,index=False)
    print(summary)


if __name__ == '__main__':
    run()
