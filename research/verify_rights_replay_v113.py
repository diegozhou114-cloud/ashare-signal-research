"""Independent Decimal/order/share audit; no producer or executor imports."""
import ast
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_HALF_UP
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def money(value):
    return D(value).quantize(D('.01'), rounding=ROUND_HALF_UP)


def norm(value):
    if isinstance(value, dict):
        return {k:norm(v) for k,v in value.items() if v is not None}
    if isinstance(value, list):
        return [norm(v) for v in value]
    return value


def stable_rows(rows):
    rows = deepcopy(rows)
    for row in rows:
        if row.get('stale_marks_json') is not None:
            row['stale_marks_json'] = sorted(json.loads(row['stale_marks_json']), key=lambda x:x['symbol'])
    return norm(rows)


def check_economics(record, frames, events, sessions):
    detail, result = record['replay_detail'], record['result']
    journal, quantities, filled = detail['simulated_journal'], Counter(), []
    cash = D(200000)
    cash_by_date = {}
    for item in journal:
        cash += D(item['cash_delta'])
        cash_by_date[item['date']] = cash
        if item['kind'] in ('buy', 'sell'):
            quantity, price, fees = item['quantity'], D(item['price']), D(item['fees'])
            expected = money(quantity * price + fees) if item['kind'] == 'buy' else -money(quantity * price - fees)
            assert D(item['cash_delta']) == -expected
            quantities[item['symbol']] += quantity if item['kind'] == 'buy' else -quantity
            assert quantities[item['symbol']] >= 0
            filled.append(item)
        elif item['kind'] == 'MIXED_SHARE_CREDIT':
            assert item['quantity'] == item['bonus_qty'] + item['transfer_qty']
            assert D(item['cash_delta']) == 0 and item['new_share_tax_age_verified'] is False
            quantities[item['symbol']] += item['quantity']
    assert cash == D(result['end_cash_cny'])
    physical, tax = Counter(), Counter()
    for row in detail['physical_lots']: physical[row['symbol']] += row['quantity']
    for row in detail['tax_lots']: tax[row['symbol']] += row['quantity']
    assert {s:q for s,q in quantities.items() if q} == {s:q for s,q in physical.items() if q}
    assert sum(physical.values()) == result['end_physical_shares']
    # An interruption may occur before the day's close commits tax lots.
    if result['first_interruption'] is None:
        assert {s:q for s,q in physical.items() if q} == {s:q for s,q in tax.items() if q}
    orders = [o for o in detail['orders'] if o['filled_qty']]
    assert len(orders) == len(filled) == result['fills']
    for order, item in zip(orders, filled, strict=True):
        assert (order['date'], order['symbol'], order['side'], order['filled_qty']) == (item['date'], item['symbol'], item['kind'], item['quantity'])
        assert D(order['price']) == D(item['price']) and D(order['fees']) == D(item['fees'])
        frame, day = frames[order['symbol']], pd.Timestamp(order['date'])
        raw = D(str(frame.at[day, 'raw_open']))
        sign = 1 if order['side'] == 'buy' else -1
        assert D(order['price']) == raw * (1 + sign * D(result['slippage_bps']) / 10000)
        notional = D(order['price']) * order['filled_qty']
        # These two anchors predate2015. Fees remain the frozen unverified scenario.
        fee = max(D(5), money(notional * D('.0003'))) + money(notional * D('.00002'))
        if order['side'] == 'sell': fee += money(notional * D('.001'))
        assert D(order['fees']) == fee and D(order['notional']) == money(notional)
        previous = sessions[sessions.get_loc(day) - 1]
        assert previous in frame.index and raw * order['filled_qty'] <= D(str(frame.at[previous, 'amount'])) * D('.01')
        if order['side'] == 'buy': assert order['filled_qty'] % 100 == 0
    new_claims = []
    for claim in detail['claims']:
        event = claim['event']
        if event['event_id'] not in events:
            continue
        assert event == events[event['event_id']]
        assert claim['original_qty'] > 0 and claim['remaining_qty'] in (0, claim['original_qty'])
        qty = claim['original_qty']
        entitlement = sum((j['quantity'] if j['kind'] == 'buy' else -j['quantity']) for j in journal
                          if j.get('symbol') == event['symbol'] and j['kind'] in ('buy', 'sell') and j['date'] <= event['record_date'])
        assert entitlement == qty
        assert D(claim['gross']) == money(D(event['cash_per_share']) * qty)
        assert D(claim['net_cash']) == money(D(event['announced_net_cash_per_share']) * qty)
        assert D(claim['upfront_tax']) == D(claim['gross']) - D(claim['net_cash'])
        assert D(claim['locked_tax']) == money(D(event['announced_short_supplement_per_old_share']) * (qty - claim['remaining_qty']))
        assert D(claim['tax_paid']) == -sum((D(j['cash_delta']) for j in journal if j['kind'] == 'SIMULATED_TAX_DEBIT' and j['event_id'] == event['event_id']), D(0))
        if claim['paid']:
            paid = [j for j in journal if j['kind'] == 'cash_dividend' and j['event_id'] == event['event_id']]
            assert len(paid) == 1 and paid[0]['date'] == event['pay_date']
            assert D(paid[0]['cash_delta']) == D(claim['net_cash'])
        credits = [j for j in journal if j['kind'] == 'MIXED_SHARE_CREDIT' and j['event_id'] == event['event_id']]
        if claim['active']:
            assert len(credits) == 1 and credits[0]['date'] == event['credit_date']
            assert D(credits[0]['bonus_qty']) == qty * D(event['bonus_per_share'])
            assert D(credits[0]['transfer_qty']) == qty * D(event['transfer_per_share'])
            for lot in detail['tax_lots']:
                if lot.get('event_id') == event['event_id']:
                    assert lot['acquired'] is None and lot['tax_age_unknown'] is True
        else:
            assert not credits
        new_claims.append(dict(event_id=event['event_id'], original_qty=qty, paid=claim['paid'], remaining_qty=claim['remaining_qty'],
                               gross=claim['gross'], initial_net=claim['net_cash'], supplement_paid=claim['tax_paid']))
    for batch in detail['batches']:
        trades = [o for o in orders if o['batch_id'] == batch['batch_id']]
        costs = sum((money(D(o['notional']) + D(o['fees'])) for o in trades if o['side'] == 'buy'), D(0))
        proceeds = sum((money(D(o['notional']) - D(o['fees'])) for o in trades if o['side'] == 'sell'), D(0))
        assert D(batch['entry_cost']) == costs and D(batch['sale_proceeds']) == proceeds
        if batch['net_pnl_cny'] is not None:
            dividend = sum((D(c['net_cash']) - D(c['locked_tax']) for c in detail['claims'] if c.get('economic_batch_id') == batch['batch_id']), D(0))
            assert D(batch['net_pnl_cny']) == money(proceeds - costs + dividend)
    if result['net_return'] is not None:
        assert not result['reasons'] and not result['unknown_execution_inputs']
        assert result['first_interruption'] is None and not result['end_physical_shares']
        assert all(c['active'] and c['paid'] and not c['remaining_qty'] and D(c['locked_tax']) == D(c['tax_paid']) for c in detail['claims'])
        assert all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity'])
        assert D(result['net_pnl_cny']) == cash - 200000 == sum((D(b['net_pnl_cny']) for b in detail['batches']), D(0))
        assert result['net_return'] == float((cash - 200000) / 200000)
    return new_claims


def run(protocol):
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    old_executor = (ROOT / 'physical_replay_v95.py').read_text()
    assert (ROOT / 'physical_replay_v113.py').read_text() == old_executor.replace(
        'from transfer_settlement_v45 import TransferSimulationLedger as SimulationLedger',
        'from derived_rights_settlement_v113 import DerivedRightsLedger as SimulationLedger')
    for function in ('execute', 'no_trade_fact'):
        def tree(path):
            nodes = ast.parse((ROOT / path).read_text()).body
            return ast.dump(next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == function))
        assert tree('asr_deferred_sleeves_v95a.py') == tree('deferred_sleeve_v113.py')
    summary = read(spec['report_directory'] + '/summary.json')
    for path, digest in summary['output_sha256'].items(): assert sha(path) == digest, path
    with gzip.open(ROOT / spec['data_directory'] / 'cases.jsonl.gz', 'rt') as stream:
        records = [json.loads(line) for line in stream]
    by_key = {tuple(r['result'][k] for k in ('signal_date', 'model', 'slippage_bps')):r for r in records}
    assert len(records) == len(by_key) == 18
    expected_keys = {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    assert set(by_key) == expected_keys
    source = read(spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'], parse_dates=['date']).date)
    manifest = read('data_research/asr_v8/manifest.json')
    paths = {r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    frames = {}
    for r in records:
        for order in r['replay_detail']['orders']:
            if order['filled_qty'] and order['symbol'] not in frames:
                info = paths[order['symbol']]
                path = 'data_research/asr_v8/' + info['file']
                assert sha(path) == info['sha256']
                frames[order['symbol']] = pd.read_parquet(ROOT / path).set_index('date').sort_index()
    events = {e['event_id']:e for e in read(spec['terms_audit'])['accepted_events']}
    published = read(spec['report_directory'] + '/case_results.json')
    merged, claims, changed, newly = [], [], [], []
    untouched_count = 0
    with gzip.open(ROOT / spec['original_cases'], 'rt') as old_stream, gzip.open(ROOT / spec['parent_classifications'], 'rt') as prior_stream:
        for old_line, prior_line in zip(old_stream, prior_stream, strict=True):
            old, prior = json.loads(old_line), json.loads(prior_line)
            key = tuple(prior['result'][k] for k in ('signal_date', 'model', 'slippage_bps'))
            if key not in by_key:
                merged.append(prior['result']); untouched_count += 1; continue
            record = by_key[key]
            assert record['original_case_line_sha256'] == hashlib.sha256(old_line.encode()).hexdigest()
            assert record['parent_classification_line_sha256'] == hashlib.sha256(prior_line.encode()).hexdigest()
            detail, result = record['replay_detail'], record['result']
            if record['original_economic_trace_unchanged']:
                for field in ('equity', 'orders'):
                    assert stable_rows(old[field]) == stable_rows(detail[field])
                for field in ('batches','candidates','simulated_journal','claims','physical_lots','tax_lots','h5_state'):
                    assert norm(old[field]) == norm(detail[field])
                assert result == prior['result']
            else:
                stop = old['result']['first_interruption']
                assert stop['reason'] == 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE'
                assert any((e['symbol'], e['record_date'], e['ex_date']) == (stop['symbol'], stop['record_date'], stop['ex_date']) for e in events.values())
                cutoff = stop['date']
                assert old['candidates'] == detail['candidates']
                assert stable_rows(old['orders']) == stable_rows([o for o in detail['orders'] if o['date'] <= cutoff])
                assert stable_rows([e for e in old['equity'] if e['date'] < cutoff]) == stable_rows([e for e in detail['equity'] if e['date'] < cutoff])
                assert old['simulated_journal'] == detail['simulated_journal'][:len(old['simulated_journal'])]
                # Any newly classified input must have an exact dated fact and a fresh zero-fill order.
                proofs = record['freshly_checked_opening_explanations']
                removed = []
                for side in ('buy', 'sell'):
                    facts = {(f['symbol'], f['exact_opening_date']):f for f in read(spec[side + '_facts'])}
                    for p in proofs[side]:
                        assert facts[p['symbol'], p['date']]['fact_id'] == p['fact_id']
                        orders = [o for o in detail['orders'] if (o['symbol'],o['date'],o['side']) == (p['symbol'],p['date'],side)]
                        assert len(orders) == 1 and orders[0]['status'] == 'BLOCKED' and orders[0]['filled_qty'] == 0
                        assert orders[0]['reason'] == 'MISSING_CURRENT_BAR'
                        assert all(orders[0].get(k) is None for k in ('price','notional','fees','cash_after'))
                        removed.append({k:p[k] for k in ('symbol','date','reason')})
                assert [u for u in detail['result']['unknown_execution_inputs'] if u not in removed] == result['unknown_execution_inputs']
                changed.append(dict(signal_date=key[0], model=key[1], bps=key[2]))
            claims.extend([dict(signal_date=key[0], model=key[1], bps=key[2], **c) for c in check_economics(record, frames, events, sessions)])
            if prior['result']['net_return'] is not None:
                assert result == prior['result']
            elif result['net_return'] is not None:
                newly.append(dict(signal_date=key[0], model=key[1], bps=key[2]))
            merged.append(result)
    assert merged == published and len(merged) == 6030 and untouched_count == 6012
    assert len(changed) == summary['changed_traces'] and len(records) == summary['account_replays']
    assert sum(r['net_return'] is not None for r in merged) == summary['resolved_cases']
    frame = pd.DataFrame(merged)
    for comparison in summary['comparisons']:
        common = frame[frame.slippage_bps.eq(comparison['slippage_bps'])].pivot(index='signal_date', columns='model', values='net_return').dropna()
        assert len(common) == comparison['common_resolved_cohorts']
        for model in spec['models']:
            assert abs(common[model].mean() - comparison['conditional_mean_net_returns'][model]) < 1e-15
            assert common[model].gt(0).mean() == comparison['conditional_positive_sleeve_frequencies'][model]
        assert comparison['qualified_win_rate'] is comparison['full_period_mean_net_returns'] is None
    audit = dict(status='PASS_V113_18_REPLAYS_CASH_SHARES_TAX_PREFIX_AND_6030_MERGE',
        verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha('research/verify_rights_replay_v113.py'),
        protocol_sha256=sha(protocol), imports_producer_or_executor=False,
        replayed_cases=18, unreplayed_parent_results_preserved=untouched_count,
        changed_traces=changed, newly_resolved_cases=newly, issuer_claim_checks=claims,
        source_histories_rehashed=len(frames), resolved_cases=summary['resolved_cases'],
        new_http_requests=0, new_model_fits=0, new_unseen_return_samples=0,
        actual_broker_reconciled=False, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, output_sha256=summary['output_sha256'])
    with (ROOT / spec['report_directory'] / 'verification.json').open('x') as out:
        json.dump(audit, out, ensure_ascii=False, indent=2, allow_nan=False); out.write('\n')
    print(json.dumps({k:v for k,v in audit.items() if k not in ('output_sha256','issuer_claim_checks','changed_traces')}, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
