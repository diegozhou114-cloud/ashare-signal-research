"""Isolated one-lot 600270 -> 601598 accounting fixture, never model settlement."""
from copy import deepcopy
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
import json
import re

import pandas as pd

from asr_collect_evidence_v12 import PUB, SPEC, checked_spec
from asr_reference_ingest import ROOT, dump, sha
from asr_replay_v8 import calendar
from asr_settlement_v7_scenarios import scenario_fees
from cash_settlement import money, number
from settlement_v7 import DailyNetCashLedger


def exchange_bounds(quantity, ratio):
    q, ratio = number(quantity), number(ratio)
    if q <= 0 or q != int(q) or ratio <= 0:
        raise ValueError('Requires positive integer physical shares and ratio')
    exact = q*ratio
    low, high = int(exact.to_integral_value(rounding=ROUND_FLOOR)), int(exact.to_integral_value(rounding=ROUND_CEILING))
    return dict(old_physical_quantity=int(q), theoretical_new_quantity=str(exact),
        lower_quantity=low, upper_quantity=high, uniquely_determined=low == high,
        actual_custody_allocation_verified=False, automatic_cash_option_cny=None)


class ExchangeFixtureLedger(DailyNetCashLedger):
    """No claims or multiple lots: unresolved allocation cannot enter the ledger.

    Assumes the ordinary unrestricted scenario shares arrive by first listing.
    Original acquisition dates are carried for this fixture only; tax continuity
    and account-level share delivery have NOT been established by this adapter.
    """
    def __init__(self, capital, sessions, event):
        e = deepcopy(event)
        if (e.get('primary_verified') is not True or e['old_symbol'] != 'sh600270' or
                e['new_symbol'] != 'sh601598' or number(e['exchange_ratio']) != Decimal('3.8225') or
                not e.get('primary_refs') or any(not re.fullmatch('[0-9a-f]{64}', r['sha256']) for r in e['primary_refs'])):
            raise ValueError('Unsupported/unverified exchange fixture')
        last, record, listing = pd.to_datetime([e[k] for k in ['last_trading_date', 'record_date', 'first_listing_date']])
        if any(pd.isna(d) for d in [last, record, listing]) or not last < record < listing:
            raise ValueError('Invalid exchange clocks')
        super().__init__(capital, sessions, [])
        self.exchange = e

    def _trade_symbol(self, symbol):
        super()._trade_symbol(symbol)
        e = self.exchange
        if ((symbol == e['old_symbol'] and self.day > pd.Timestamp(e['last_trading_date'])) or
                (symbol == e['new_symbol'] and self.day < pd.Timestamp(e['first_listing_date']))):
            raise ValueError('Exchange suspension or not yet listed')

    def on_open(self, date):
        super().on_open(date)
        e = self.exchange
        if self.day != pd.Timestamp(e['first_listing_date']):
            return
        physical = [l for l in self.physical_lots if l['quantity']]
        taxes = [l for l in self.tax_lots if l['quantity']]
        if (self.claims or len(physical) != 1 or len(taxes) != 1 or
                physical[0]['symbol'] != e['old_symbol'] or taxes[0]['symbol'] != e['old_symbol'] or
                physical[0]['quantity'] != taxes[0]['quantity'] or
                physical[0]['acquired'] != taxes[0]['acquired'] or
                physical[0]['acquired'] > pd.Timestamp(e['record_date'])):
            raise ValueError('Only a single matched physical/tax lot without claims is supported')
        bounds = exchange_bounds(physical[0]['quantity'], e['exchange_ratio'])
        if not bounds['uniquely_determined']:
            raise ValueError('Fractional allocation unresolved; no floor/round assumption allowed')
        for lot in physical+taxes:
            lot.update(symbol=e['new_symbol'], quantity=bounds['lower_quantity'])
        self.open_quantities = self.quantities(self.physical_lots)
        self._record('share_exchange_fixture', old_symbol=e['old_symbol'], new_symbol=e['new_symbol'],
            **bounds, delivery_at_listing_is_scenario=True, tax_continuity_verified=False)


def run():
    checked_spec()
    reviewed = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())
    event = next(e for e in reviewed['share_lineages'] if e['old_symbol'] == 'sh600270')
    case = next(e for e in reviewed['exit_cases'] if e['symbol'] == 'sh600270')
    event = dict(event, last_trading_date=case['verified_last_exchange_trading_date'], primary_verified=True)
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    bars, inputs = {}, {}
    for r in manifest['results']:
        if r['symbol'] in [event['old_symbol'], event['new_symbol']]:
            path = ROOT/'data_research/asr_v8'/r['bars']['file']
            if sha(path) != r['bars']['sha256']:
                raise ValueError('Changed historical raw bars')
            bars[r['symbol']] = pd.read_parquet(path).set_index('date')
            inputs[str(path.relative_to(ROOT))] = sha(path)
    start, end = pd.Timestamp(event['last_trading_date']), pd.Timestamp(event['first_listing_date'])
    sessions = calendar()
    sessions = sessions[(sessions >= start) & (sessions <= end)]
    outputs = []
    for quantity in [400, 800]:
        for slip in [5, 10, 20]:
            ledger = ExchangeFixtureLedger(200000, sessions, event)
            for day in sessions:
                ledger.on_open(day)
                if day in [start, end]:
                    side, symbol = ('buy', event['old_symbol']) if day == start else ('sell', event['new_symbol'])
                    raw = bars[symbol].loc[day]
                    if not raw.source_row_valid or raw.is_suspended or raw.volume <= 0:
                        raise ValueError('Invalid exact fixture trading bar')
                    q = quantity if side == 'buy' else ledger.quantities(ledger.physical_lots)[symbol]
                    price = number(raw.raw_open)*(1+(1 if side == 'buy' else -1)*number(slip)/10000)
                    fee = scenario_fees(day, symbol, q, price, side)
                    getattr(ledger, side)(symbol, q, price, fee)
                ledger.on_close()
            final = ledger.snapshot({})
            if money(200000+sum(number(r['cash_delta']) for r in ledger.receipts)) != number(final['cash']):
                raise AssertionError('Unreconciled scenario cash')
            outputs.append(dict(old_quantity=quantity, new_quantity=exchange_bounds(quantity, event['exchange_ratio'])['lower_quantity'],
                slippage_bps=slip, receipts=ledger.receipts, final_snapshot=final,
                scenario_pnl_cny=str(money(number(final['cash'])-200000))))
    result = dict(name='asr', status='FIXED_PHYSICAL_EXCHANGE_FIXTURE_ONLY', spec_sha256=sha(SPEC),
        source_sha256=sha(ROOT/'share_exchange_v12.py'), input_sha256=inputs,
        event=event, fixtures=outputs, fractional_bounds=[exchange_bounds(q, event['exchange_ratio']) for q in [100, 200, 300]],
        acquisition_and_sale_dates_fixed_from_primary_clock=True, model_orders_used=False,
        actual_custody_allocation_verified=False, actual_recovery_verified=False,
        unrestricted_shares_delivered_by_listing_is_assumption=True,
        tax_holding_period_continuity_verified=False, complete_intervening_action_coverage=False,
        historical_fees_and_rounding_are_scenarios=True, liquidity_fillability_verified=False,
        qualified_model_win_rate=None, live_trading_approved=False)
    PUB.mkdir(exist_ok=True)
    dump(PUB/'share_exchange_fixtures.json', result)
    print('Exchange fixtures:', len(outputs), 'fractional bounds:', len(result['fractional_bounds']))
    return result


if __name__ == '__main__':
    run()
