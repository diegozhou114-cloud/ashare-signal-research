"""Disclosed-fee research scenarios, separate from historical custody certification.

Only the preregistered v23 fee-only refusals are eligible. No old gate, source
event, model order, coverage row or certified historical fee is rewritten.
"""
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
import re
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, sha
from asr_cash_v14 import check_bars, eligible_events
from cash_settlement import money, number
from holding_tax_v20 import HoldingCashLedger, regime_for

SPEC = ROOT / 'research/asr_v28_disclosed_fees.json'
PUB = ROOT / 'reports_v3/asr_v28'
REGISTRATION = 'f6fd09f'


def write_new(path, value):
    with path.open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def checked_spec():
    original = subprocess.check_output(['git', 'show', REGISTRATION + ':' + str(SPEC.relative_to(ROOT))], cwd=ROOT)
    if SPEC.read_bytes() != original:
        raise ValueError('Changed preregistration')
    spec = json.loads(original)
    for file, digest in spec['frozen_sha256'].items():
        if sha(ROOT / file) != digest:
            raise ValueError('Changed frozen input: ' + file)
    return spec


def eligible_fee_case(case, spec):
    blockers = set(case['blockers'])
    return bool(blockers) and blockers <= set(spec['fee_only_blockers'])


def research_cash_event(case, review):
    """Validate reviewed facts without relabelling a rate-derived tax as announced.

    This narrow scope intentionally differs from v20's literal-supplement input
    contract. The inherited tax engine uses reviewed 5%/20% rates, not a supposed
    literal supplement field. The original event dictionary is preserved.
    """
    event = deepcopy(case['frozen_event'])
    rows = [e for e in review['events'] if (e['symbol'], e['ex_date']) == (event['symbol'], event['ex_date'])]
    if len(rows) != 1 or event != rows[0]['legacy_event']:
        raise ValueError('Unreviewed/mismatched event')
    rates = review['legacy_rates']
    if [number(rates[k]) for k in ['upfront', 'short_total', 'medium_total', 'long_total']] != list(map(Decimal, ['.05', '.20', '.10', '.05'])):
        raise ValueError('Unreviewed tax regime')
    if event['primary_verified'] is not True or not re.fullmatch('[0-9a-f]{64}', event['primary_sha256']):
        raise ValueError('Missing primary verification')
    source = next(s for s in review['sources'] if s['source_id'] == rows[0]['source_id'])
    if source['sha256'] != event['primary_sha256'] or sha(ROOT / source['file']) != source['sha256']:
        raise ValueError('Changed primary source')
    a, r, x, p = pd.to_datetime([event[k] for k in ['announcement_date', 'record_date', 'ex_date', 'pay_date']], errors='coerce')
    if any(pd.isna(d) for d in [a, r, x, p]) or not a <= r < x <= p or regime_for(r) != 'legacy':
        raise ValueError('Invalid legacy event clocks')
    if event.get('tax_conflict', False) is not False:
        raise ValueError('Conflicting tax terms')
    if number(event['cash_per_share']) <= 0 or any(number(event[k]) != 0 for k in ['bonus_per_share', 'transfer_per_share']):
        raise ValueError('Only reviewed positive pure cash supported')
    terms = rows[0]['published_terms']
    if terms['unit_shares'] != 1 or number(terms['gross']) != number(event['cash_per_share']):
        raise ValueError('Gross amount/unit differs')
    if number(terms['upfront_net']) != number(terms['gross']) * (1 - number(rates['upfront'])):
        raise ValueError('Published net/rate conflict')
    diagnostic = case['tax_diagnostics']
    if diagnostic['published_tax_inconsistent'] or number(diagnostic['per_share']['short_supplement']) != number(terms['gross']) * Decimal('.15'):
        raise ValueError('Frozen derived supplement conflict')
    return event


class ResearchCashLedger(HoldingCashLedger):
    """Use v20 daily-net FIFO with the separately validated v28 cash contract."""
    def __init__(self, capital, sessions, case, review):
        super().__init__(capital, sessions, [])
        event = research_cash_event(case, review)
        record = pd.Timestamp(event['record_date'])
        if record < self.calendar[0] or record not in self.calendar:
            raise ValueError('Missing entitlement session')
        self.events = [event]


def disclosed_fees(quantity, price, side, policy, multiplier):
    q, p, m = number(quantity), number(price), number(multiplier)
    if side not in ['buy', 'sell'] or q <= 0 or q != int(q) or p <= 0 or str(multiplier) not in policy['broker_fee_multipliers']:
        raise ValueError('Invalid fee scenario input')
    notional = money(q * p)
    commission = money(max(number(policy['minimum_commission_cny']), notional * number(policy['commission_rate'])) * m)
    transfer = money(notional * number(policy['transfer_notional_rate']) * m)
    stamp = money(notional * number(policy['sell_stamp_rate'])) if side == 'sell' else Decimal('0.00')
    return dict(notional=str(notional), commission=str(commission), transfer_fee=str(transfer), stamp_tax=str(stamp),
                total=str(commission + transfer + stamp))


def replay(case, bars, calendar, catalog, review, spec, multiplier):
    event = research_cash_event(case, review)
    orders = deepcopy(case['orders'])
    if eligible_events(orders, catalog, {(event['symbol'], event['ex_date']): event}) != [event]:
        raise ValueError('Missing target or additional entitlement')
    start = min(o['date'] for o in orders)
    end = max([o['date'] for o in orders] + [event['pay_date']])
    after = calendar[calendar >= pd.Timestamp(end)]
    if after.empty:
        raise ValueError('Payment beyond frozen calendar')
    sessions = calendar[(calendar >= pd.Timestamp(start)) & (calendar <= after[0])]
    check_bars(orders, bars, sessions)
    ledger = ResearchCashLedger(spec['capital_cny'], sessions, case, review)
    frame = bars.set_index('date')
    snapshots, fees = [], []
    for day in sessions:
        ledger.on_open(day)
        for order in orders:
            if order['date'] != str(day.date()):
                continue
            direction = 1 if order['side'] == 'buy' else -1
            price = number(frame.loc[day, 'raw_open']) * (1 + direction * number(case['slippage_bps']) / 10000)
            cost = disclosed_fees(order['quantity'], price, order['side'], spec['fee_policy'], multiplier)
            getattr(ledger, order['side'])(order['symbol'], order['quantity'], price, cost['total'])
            fees.append(dict(date=order['date'], side=order['side'], quantity=order['quantity'], price=str(price), **cost))
        ledger.on_close()
        marks = {s: frame.loc[day, 'raw_close'] for s, q in ledger.quantities(ledger.physical_lots).items() if q}
        snapshots.append(ledger.snapshot(marks))
    if any(ledger.quantities(ledger.physical_lots).values()) or not all(c['paid'] and c['remaining_qty'] == 0 for c in ledger.claims):
        raise ValueError('Unsettled fixed component')
    if any(r['kind'] == 'tax_debit' for r in ledger.receipts):
        raise AssertionError('Invented actual broker tax debit')
    final = snapshots[-1]
    if money(number(spec['capital_cny']) + sum((number(r['cash_delta']) for r in ledger.receipts), Decimal(0))) != number(final['cash']):
        raise AssertionError('Cash mismatch')
    return dict(case_id=case['case_id'], account=case['account'], symbol=case['symbol'], batch_id=case['batch_id'],
        scenario_id=case['case_id'] + '__fee_x' + multiplier, fee_multiplier=multiplier, slippage_bps=case['slippage_bps'],
        status='PASS_DISCLOSED_FEE_FIXED_EXPOSURE_SCENARIO', original_blockers=case['blockers'],
        original_orders=orders, source_event=event, fees=fees, snapshots=snapshots, receipts=ledger.receipts,
        tax_disposals=ledger.tax_disposals, final_snapshot=final,
        economic_pnl_cny=str(money(number(final['nav_cny']) - spec['capital_cny'])),
        tax_supplement_basis='REVIEWED_RATE_DERIVATION_NOT_ANNOUNCED_LITERAL',
        historical_fee_verified=False, real_brokerage_reconciliation=False, complete_event_coverage=False,
        qualified_win_rate=None, full_strategy_replay_qualified=False)


def run():
    spec = checked_spec()
    old = json.loads((ROOT / 'reports_v3/asr_v23/cases.json').read_text())
    selected = [c for c in old if eligible_fee_case(c, spec)]
    if [c['case_id'] for c in old] != spec['all_case_ids'] or [c['case_id'] for c in selected] != spec['fee_only_case_ids']:
        raise ValueError('Changed target scope')
    PUB.mkdir(exist_ok=False)
    review = json.loads((ROOT / 'research/asr_v23_reviewed_blockers.json').read_text())
    catalog = pd.read_csv(ROOT / 'data_research/asr_v13/canonical_event_catalog.csv')
    calendar = pd.DatetimeIndex(pd.read_csv(ROOT / 'data_research/time_extension_v4/bars/sh000300.csv').date).sort_values()
    manifest = json.loads((ROOT / 'data_research/asr_v8/manifest.json').read_text())
    paths = {r['symbol']: ROOT / 'data_research/asr_v8' / r['bars']['file'] for r in manifest['results'] if 'bars' in r}
    bars = {s: pd.read_parquet(paths[s]) for s in {c['symbol'] for c in selected}}
    results = []
    for case in selected:
        for multiplier in spec['fee_policy']['broker_fee_multipliers']:
            results.append(replay(case, bars[case['symbol']], calendar, catalog[catalog.symbol == case['symbol']], review, spec, multiplier))
    dispositions = [dict(case_id=c['case_id'], account=c['account'], batch_id=c['batch_id'], symbol=c['symbol'],
        original_status=c['status'], original_blockers=c['blockers'],
        research_scenarios=[r['scenario_id'] for r in results if r['case_id'] == c['case_id']],
        custody_certified=False, full_strategy_replay_qualified=False) for c in old]
    write_new(PUB / 'cases.json', results)
    write_new(PUB / 'dispositions.json', dispositions)
    sensitivity = []
    for case in selected:
        scenarios = [r for r in results if r['case_id'] == case['case_id']]
        row = dict(case_id=case['case_id'], account=case['account'], symbol=case['symbol'], batch_id=case['batch_id'])
        base_fee = sum(number(f['total']) for f in scenarios[0]['fees'])
        base_pnl = number(scenarios[0]['economic_pnl_cny'])
        for scenario in scenarios:
            m = scenario['fee_multiplier']
            extra = sum(number(f['total']) for f in scenario['fees']) - base_fee
            if base_pnl - number(scenario['economic_pnl_cny']) != extra:
                raise AssertionError('Fee stress reconciliation failed')
            row['pnl_fee_x' + m] = scenario['economic_pnl_cny']
            row['additional_fees_x' + m] = str(extra)
        sensitivity.append(row)
    with (PUB / 'fee_sensitivity.csv').open('x') as handle:
        pd.DataFrame(sensitivity).to_csv(handle, index=False)
    summary = dict(name='asr', phase=spec['phase'], status='PAPER_ONLY_BLOCKED', preregistration_commit=REGISTRATION,
        full_scope_associations=2038, full_scope_events=662, prior_refusal_targets=len(old), research_fee_only_targets=len(selected),
        research_fee_only_targets_by_model=dict(Counter(c['account'].split('__')[0] for c in selected)),
        independent_issuer_events=len({(c['symbol'], c['ex_date']) for c in selected}),
        scenario_count=len(results), retained_nonfee_refusals=len(old)-len(selected),
        scenario_policy=spec['fee_policy'], old_coverage_unchanged=True, old_strict_gate_unchanged=True,
        source_event_review_progress_unchanged=True, new_historical_fee_certifications=0, new_custody_settlement_passes=0,
        qualified_win_rate=None, model_retrained=False, new_market_backtest=False, new_fixed_exposure_scenario_pnl=True,
        original_overdue_batches_closed=0, live_trading_approved=False, network_requests=0,
        settlement_arithmetic_verification_performed=False, settlement_arithmetic_error_cny=None,
        external_review='NOT_USED_USER_REQUEST')
    write_new(PUB / 'summary.json', summary)
    print({k: v for k, v in summary.items() if k != 'scenario_policy'})


if __name__ == '__main__':
    run()
