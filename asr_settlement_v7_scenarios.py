"""Primary-backed event fixtures, not ASR model signals or a performance backtest."""
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd

from asr_historical_universe import load_lineages
from asr_primary_fetch import verified_receipt
from asr_reference_ingest import ROOT, dump, sha
from cash_settlement import money, number
from settlement_v7 import DailyNetCashLedger, transfer_fee


def scenario_fees(day, symbol, quantity, price, side):
    notional = money(number(quantity)*number(price))
    commission = money(max(Decimal('5'), notional*Decimal('.0003')))
    stamp = (money(notional*(Decimal('.001') if day < pd.Timestamp('2023-08-28') else Decimal('.0005')))
             if side == 'sell' else Decimal('0'))
    return commission+stamp+transfer_fee(day, symbol, notional)


def verified_inputs():
    events = json.loads((ROOT/'research/asr_v7_verified_cash_events.json').read_text())
    cmb = json.loads((ROOT/'research/asr_v6_verified_cash_event.json').read_text())
    cmb['primary_file'] = 'data_research/asr_v6/cmb_2024_primary.pdf';events.append(cmb)
    rules = json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())
    for r in events+rules['rules']:
        path, expected = (r['primary_file'], r['primary_sha256']) if 'event_id' in r else (r['file'], r['sha256'])
        source = ROOT/path
        if not source.exists():
            source = verified_receipt(r.get('primary_url', r.get('url')), expected)
        if sha(source) != expected: raise ValueError('Changed primary receipt')
    return events


def run():
    events = verified_inputs();lineages = load_lineages()
    original = ROOT/'data_research/time_extension_v4'
    original_manifest = json.loads((original/'manifest.json').read_text())
    benchmark = original/'bars/sh000300.csv'
    if sha(benchmark) != original_manifest['files'][benchmark.name]: raise ValueError('Changed calendar')
    calendar = pd.DatetimeIndex(pd.read_csv(benchmark).date)
    results, comparisons = [], []
    gaps = pd.read_csv(ROOT/'data_research/asr_v6/qualified/factor_event_gaps.csv')
    for event in events:
        symbol = event['symbol'];path = original/'bars'/(symbol+'.csv')
        if sha(path) != original_manifest['files'][path.name]: raise ValueError('Changed raw bars')
        frame = pd.read_csv(path, parse_dates=['date']).set_index('date')
        record = pd.Timestamp(event['record_date']);ex = pd.Timestamp(event['ex_date'])
        end = calendar[calendar.get_loc(pd.Timestamp(event['pay_date']))+1]
        sessions = calendar[(calendar >= record) & (calendar <= end)]
        for mode in ['buy_hold_sell', 'same_day_sell_rebuy']:
            ledger = DailyNetCashLedger(200000, sessions, [event], lineages)
            snapshots = []
            for i, day in enumerate(sessions):
                ledger.on_open(day);row = frame.loc[day];price = row.raw_open
                if i == 0:
                    ledger.buy(symbol, 1000, price, scenario_fees(day, symbol, 1000, price, 'buy'))
                if mode == 'same_day_sell_rebuy' and day == ex:
                    ledger.sell(symbol, 500, price, scenario_fees(day, symbol, 500, price, 'sell'))
                    ledger.buy(symbol, 500, price, scenario_fees(day, symbol, 500, price, 'buy'))
                if day == end:
                    ledger.sell(symbol, 1000, price, scenario_fees(day, symbol, 1000, price, 'sell'))
                ledger.on_close();snapshot = ledger.snapshot({symbol:row.raw_close});snapshots.append(snapshot)
                if day == ex:
                    assert snapshot['locked_tax'] == '0'
                    assert all(l['acquired'] == record for l in ledger.tax_lots if l['quantity'])
            tax = money(number(event['cash_per_share'])*1000*Decimal('.20'))
            assert Decimal(snapshots[-1]['locked_tax']) == tax
            results.append(dict(event_id=event['event_id'], symbol=symbol, mode=mode,
                initial_cash_cny=200000, quantity=1000, raw_bar_sha256=sha(path),
                final_snapshot=snapshots[-1], snapshots=snapshots, receipts=ledger.receipts,
                event_fixture_not_signal=True, actual_brokerage_reconciliation=False))
        if 'reference_cash_per_share' in event:
            raw = gaps[gaps.symbol.eq(symbol) & gaps.factor_observed_date.eq(event['ex_date'])]
            if len(raw) != 1: raise ValueError('Ambiguous baseline event exposure')
            raw = raw.iloc[0];previous_close = number(frame.loc[pd.Timestamp(raw.previous_bar_date)].raw_close)
            ref = event['reference_cash_per_share']
            expected = previous_close/(previous_close-number(ref)) if ref else None
            comparisons.append(dict(symbol=symbol, ex_date=event['ex_date'], cash_per_share=event['cash_per_share'],
                reference_cash_per_share=ref, previous_raw_close=str(previous_close),
                observed_hfq_ratio=raw.factor_ratio,
                announced_reference_expected_ratio=str(expected) if expected else None,
                ratio_error=float(abs(number(raw.factor_ratio)-expected)) if expected else None,
                # Evidence for differential distribution does not certify adjusted prices.
                provider_factor_certified=False, strict_settlement_qualified=False))
    pub = ROOT/'reports_v3/asr_v7';pub.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(comparisons).to_csv(pub/'cash_vs_reference.csv', index=False)
    result = dict(name='asr', status='PARTIAL_PRIMARY_BACKED_DAILY_NET_SETTLEMENT',
        primary_cash_events=len(events), new_reviewed_events=len(events)-1, scenarios=len(results), results=results,
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [
            ROOT/'research/asr_v7_verified_cash_events.json', ROOT/'research/asr_v7_primary_rules.json',
            ROOT/'research/asr_v7_code_lineage.json', ROOT/'settlement_v7.py', Path(__file__)]},
        selection='13 original ASR/Ridge holding cash-factor disagreements plus original CMB accounting control; no PnL selection',
        fee_qualification='Transfer schedule primary-backed; commission0.03% min5 and stamp0.1%/0.05% boundary2023-08-28 remain scenario assumptions',
        rounding='Per-claim cent HALF_UP simulation convention, no actual broker receipt',
        tax_basis='Single natural-person account/custodian; daily-net FIFO;<=28calendar-day disposals only',
        no_tax_debit_date_invented=True, no_adjustment_factor_share_creation=True,
        strict_pit_qualified=False, full_asr_replay=False, model_retrained=False, new_win_rate=None,
        full_corporate_action_coverage=False, live_trading_approved=False)
    dump(pub/'settlement_scenarios.json', result)
    print('SETTLEMENT V7', len(events), 'primary events;', len(results), 'fixtures passed')
    return result


if __name__ == '__main__': run()
