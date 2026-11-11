"""Independent Decimal reconstruction; imports no production accounting code."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import subprocess
import time

import pandas as pd

ROOT = Path(__file__).resolve().parent
PUB = ROOT / 'reports_v3/asr_v28'
D = Decimal


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cents(value):
    return D(str(value)).quantize(D('.01'), rounding=ROUND_HALF_UP)


def load(file):
    return json.loads((ROOT / file).read_text())


def committed(file, revision):
    assert (ROOT / file).read_bytes() == subprocess.check_output(['git', 'show', revision + ':' + file], cwd=ROOT), file


def independent_case(result, source, spec, bars, calendar, catalog, frames):
    """The frozen nine components each contain one complete physical buy/sell.

    Reconstruct that concrete scope from CSV orders, not the scenario ledger.
    Larger or overlapping components must fail rather than inherit this shortcut.
    """
    orders = source['orders']
    assert result['original_orders'] == orders and len(orders) == 2
    buy, sell = orders
    assert buy['side'] == 'buy' and sell['side'] == 'sell'
    quantity = int(D(buy['original_filled_qty']))
    assert quantity > 0 and quantity % 100 == 0
    assert buy['quantity'] == sell['quantity'] == quantity == source['original_quantity']
    assert buy['date'] == source['entry_date'] < sell['date'] == source['exit_date']
    assert source['batch_ids'] == [source['batch_id']]
    batches, csv_orders = frames[source['account']]
    batch = batches[batches.batch_id.map(int) == source['batch_id']].iloc[0]
    assert batch.symbol == source['symbol'] and batch.closed == 'True'
    assert (batch.entry_date, batch.exit_date) == (buy['date'], sell['date'])
    # Independently check the whole same-symbol interval component.
    overlapping = batches[(batches.symbol == source['symbol']) & (batches.entry_date <= sell['date']) &
                          ((batches.exit_date == '') | (batches.exit_date >= buy['date']))]
    assert overlapping.batch_id.map(int).tolist() == source['batch_ids']
    residuals = []
    for order in orders:
        row = csv_orders.iloc[order['source_order_row']]
        assert (row.date, row.symbol, row.side, int(D(row.batch_id))) == (
            order['date'], order['symbol'], order['side'], source['batch_id'])
        assert row.status == 'filled' and D(row.requested_qty) == D(row.filled_qty)
        for key in ['filled_qty', 'requested_qty', 'raw_price', 'execution_price', 'notional', 'commission', 'transfer_fee', 'stamp_tax']:
            error = abs(D(row[key]) - D(order['original_' + key]))
            assert error <= (D('1e-10') if key.endswith('_qty') else D('1e-9'))
            residuals.append(error)
    event = result['source_event']
    assert event == source['frozen_event']
    record, ex, pay = (event[k] for k in ['record_date', 'ex_date', 'pay_date'])
    assert buy['date'] <= record < ex <= sell['date'] < pay
    assert event['announcement_date'] <= record
    assert (pd.Timestamp(sell['date']) - pd.Timestamp(buy['date'])).days <= 28
    assert event['bonus_per_share'] == event['transfer_per_share'] == '0'
    assert event.get('tax_conflict') is False
    # All observed entitlements in this complete component, including unknown dates.
    held_events = []
    for row in catalog[catalog.symbol == source['symbol']].itertuples():
        held = (buy['date'] <= row.record_date < sell['date']) if pd.notna(row.record_date) else (buy['date'] < row.ex_date <= sell['date'])
        if held:
            held_events.append((row.symbol, row.ex_date))
    assert held_events == [(source['symbol'], ex)]
    sessions = [d for d in calendar if buy['date'] <= d <= next(d for d in calendar if d >= pay)]
    assert [s['date'] for s in result['snapshots']] == sessions
    gross = cents(quantity * D(event['cash_per_share']))
    upfront = cents(quantity * D(event['cash_per_share']) * D('.05'))
    supplement = cents(quantity * D(event['cash_per_share']) * D('.15'))
    net = gross - upfront
    cash = D(spec['capital_cny'])
    held = 0
    receipts, expected_fees, snapshots = [], [], []
    policy, multiplier = spec['fee_policy'], D(result['fee_multiplier'])
    def receipt(day, kind, delta=0, **fields):
        receipts.append(dict(date=day, kind=kind, cash_delta=str(cents(delta)), **fields))
    for day in sessions:
        if day == ex:
            receipt(day, 'dividend_receivable', event_id=event['event_id'], gross=str(gross))
        opening = held
        for order in orders:
            if order['date'] != day:
                continue
            bar = bars.loc[day]
            assert bar.source_row_valid == True and bar.is_st == False and bar.is_suspended == False
            assert D(str(bar.raw_open)) == D(order['original_raw_price']) > 0
            sign = 1 if order['side'] == 'buy' else -1
            price = D(str(bar.raw_open)) * (1 + sign * D(str(result['slippage_bps'])) / 10000)
            notional = cents(quantity * price)
            commission = cents(max(D(policy['minimum_commission_cny']), notional * D(policy['commission_rate'])) * multiplier)
            transfer = cents(notional * D(policy['transfer_notional_rate']) * multiplier)
            stamp = cents(notional * D(policy['sell_stamp_rate'])) if sign < 0 else D('0.00')
            fee = commission + transfer + stamp
            delta = -cents(quantity * price + fee) if sign > 0 else cents(quantity * price - fee)
            # Do not spend either a future dividend or a locked tax reserve.
            reserve_at_open = supplement if ex <= day else D(0)
            if sign > 0:
                assert -delta <= max(D(0), cash - reserve_at_open)
            cash += delta
            held += sign * quantity
            receipt(day, order['side'], delta, symbol=source['symbol'], quantity=quantity, price=str(price), fees=str(fee))
            expected_fees.append(dict(date=day, side=order['side'], quantity=quantity, price=str(price), notional=str(notional),
                commission=str(commission), transfer_fee=str(transfer), stamp_tax=str(stamp), total=str(fee)))
        if held != opening:
            receipt(day, 'daily_net_tax_position', symbol=source['symbol'], net_quantity=held-opening)
        active = day >= ex
        if day == next(d for d in calendar if d >= pay):
            cash += net
            receipt(day, 'cash_dividend', net, event_id=event['event_id'], scheduled_date=pay,
                credit_timing='conservative_session_close', gross=str(gross), upfront_withholding=str(upfront),
                withholding_is_scenario_not_account_receipt=True)
        stock = cents(held * D(str(bars.loc[day].raw_close))) if held else D('0.00')
        if held:
            assert bars.loc[day].source_row_valid == True and D(str(bars.loc[day].raw_close)) > 0
        pending = net if active and day < pay else D(0)
        reserve = supplement if active else D(0)
        snapshots.append(dict(date=day, cash=cash, available_cash=max(D(0), cash-reserve), physical_shares={source['symbol']: held},
            tax_shares={source['symbol']: held}, stock_value=stock, dividend_receivable=pending, dividend_tax_reserve=reserve,
            locked_tax=supplement if day >= sell['date'] else D(0), nav_cny=cents(cash+stock+pending-reserve),
            upfront_withholding_scenario_cny=upfront if active else D(0), tax_reserve_is_upper_bound=active and held > 0))
    assert expected_fees == result['fees'] and receipts == result['receipts']
    maximum = D(0)
    for expected, actual in zip(snapshots, result['snapshots']):
        for key, value in expected.items():
            if key in ['date', 'physical_shares', 'tax_shares', 'tax_reserve_is_upper_bound']:
                assert value == actual[key], key
            else:
                error = abs(value - D(actual[key]));maximum = max(maximum, error)
                assert error == 0, (key, value, actual[key])
        assert actual['actual_broker_tax_debits_verified'] is False
    assert result['final_snapshot'] == result['snapshots'][-1]
    assert held == 0 and D(result['economic_pnl_cny']) == cents(cash-supplement-spec['capital_cny'])
    assert D(spec['capital_cny']) + sum(D(r['cash_delta']) for r in receipts) == cash
    assert result['tax_disposals'] == [dict(event_id=event['event_id'], acquired=buy['date'], disposal=sell['date'], quantity=quantity,
        tier='SHORT', supplement_rate='0.15', tax_reserve_locked_cny=str(supplement), actual_broker_debit=False)]
    assert result['qualified_win_rate'] is None and result['full_strategy_replay_qualified'] is False
    assert not result['historical_fee_verified'] and not result['real_brokerage_reconciliation']
    return dict(scenario_id=result['scenario_id'], account=result['account'], case_id=result['case_id'], days=len(sessions),
        receipts=len(receipts), physical_quantity=quantity, economic_pnl_cny=result['economic_pnl_cny'], gross_dividend_cny=str(gross),
        upfront_withholding_scenario_cny=str(upfront), supplement_liability_cny=str(supplement),
        simulated_arithmetic_error_cny=str(maximum), original_float_metadata_max_abs_residual=str(max(residuals)))


def audit():
    committed('research/asr_v28_disclosed_fees.json', 'f6fd09f')
    committed('research/asr_v28_scenario_contract.json', 'ef4b350')
    spec = load('research/asr_v28_disclosed_fees.json')
    contract = load('research/asr_v28_scenario_contract.json')
    for group in [spec['frozen_sha256'], contract['files_sha256']]:
        for file, digest in group.items():
            assert sha(ROOT / file) == digest, file
    old = load('reports_v3/asr_v23/cases.json')
    assert [c['case_id'] for c in old] == spec['all_case_ids']
    eligible = [c for c in old if c['blockers'] and set(c['blockers']) <= set(spec['fee_only_blockers'])]
    assert [c['case_id'] for c in eligible] == spec['fee_only_case_ids']
    results = load('reports_v3/asr_v28/cases.json')
    expected_keys = {(c['case_id'], m) for c in eligible for m in ['1', '2', '4']}
    assert len(results) == len(expected_keys) == 27
    assert {(c['case_id'], c['fee_multiplier']) for c in results} == expected_keys
    dispositions = load('reports_v3/asr_v28/dispositions.json')
    assert len(dispositions) == 15
    for item, prior in zip(dispositions, old):
        assert all(item[k] == prior[k] for k in ['case_id', 'account', 'batch_id', 'symbol'])
        assert item['original_status'] == prior['status'] and item['original_blockers'] == prior['blockers']
        assert item['research_scenarios'] == [r['scenario_id'] for r in results if r['case_id'] == item['case_id']]
        assert not item['custody_certified'] and not item['full_strategy_replay_qualified']
    catalog = pd.read_csv(ROOT / 'data_research/asr_v13/canonical_event_catalog.csv')
    calendar = sorted(pd.read_csv(ROOT / 'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
    entries = load('data_research/asr_v8/manifest.json')['results']
    bars, frames = {}, {}
    for source in eligible:
        symbol, account = source['symbol'], source['account']
        if symbol not in bars:
            entry = next(e for e in entries if e['symbol'] == symbol)
            frame = pd.read_parquet(ROOT / 'data_research/asr_v8' / entry['bars']['file']).set_index('date')
            frame.index = frame.index.strftime('%Y-%m-%d');bars[symbol] = frame
        if account not in frames:
            frames[account] = [pd.read_csv(ROOT / 'data_research/asr_v11' / (account + '__' + kind + '.csv'), dtype=str).fillna('')
                               for kind in ['batches', 'orders']]
    by_id = {c['case_id']: c for c in old}
    checks = [independent_case(c, by_id[c['case_id']], spec, bars[c['symbol']], calendar, catalog, frames) for c in results]
    sensitivity = pd.read_csv(PUB / 'fee_sensitivity.csv', dtype=str).to_dict('records')
    for item in sensitivity:
        rows = [r for r in results if r['case_id'] == item['case_id']]
        base_fee = sum(D(f['total']) for f in rows[0]['fees'])
        for row in rows:
            multiplier = row['fee_multiplier']
            extra = sum(D(f['total']) for f in row['fees']) - base_fee
            assert D(item['pnl_fee_x' + multiplier]) == D(row['economic_pnl_cny'])
            assert D(item['additional_fees_x' + multiplier]) == extra
            assert D(rows[0]['economic_pnl_cny']) - D(row['economic_pnl_cny']) == extra
    summary = load('reports_v3/asr_v28/summary.json')
    assert summary['research_fee_only_targets_by_model'] == dict(Counter(c['account'].split('__')[0] for c in eligible))
    assert summary['independent_issuer_events'] == len({(c['symbol'], c['ex_date']) for c in eligible}) == 2
    assert summary['retained_nonfee_refusals'] == 6 and summary['qualified_win_rate'] is None
    value = dict(status='PASS_CONDITIONAL_RESEARCH_ARITHMETIC_ONLY', audited_at=datetime.now(timezone.utc).isoformat(),
        old_frozen_files=len(spec['frozen_sha256']), new_frozen_files=len(contract['files_sha256']),
        associations=9, independent_issuer_events=2, scenarios=27, snapshots=sum(c['days'] for c in checks),
        receipts=sum(c['receipts'] for c in checks), simulated_arithmetic_error_cny='0.00',
        actual_brokerage_reconciliation_performed=False, actual_brokerage_reconciliation_error_cny=None,
        qualified_win_rate=None, source_coverage_unchanged=True, full_strategy_replay_qualified=False,
        independent_of_production_calculator=True, audit_source_sha256=sha(Path(__file__)), checks=checks)
    with (PUB / 'evidence_audit.json').open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2);handle.write('\n')
    print({k: v for k, v in value.items() if k != 'checks'})


if __name__ == '__main__':
    try:
        audit()
    except Exception as error:
        with (PUB / ('audit_failure_' + str(time.time_ns()) + '.json')).open('x') as handle:
            json.dump(dict(type=type(error).__name__, message=str(error)), handle, ensure_ascii=False, indent=2)
        raise
