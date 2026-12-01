"""Single mainland natural-person account/custodian, cash actions only.

Physical T+1 lots and daily-net FIFO tax lots are distinct. This is an event
research ledger, not an order simulator or complete corporate-action engine.
"""
from copy import deepcopy
from decimal import Decimal

import pandas as pd

from cash_settlement import ZERO, money, number, validate_cash_event
from data_sources import is_main


def transfer_fee(date, symbol, notional):
    """CSDC verified effective-date schedule, both sides, scenario cent rounding.

    Before2015-08-01 SH used face value, so a turnover-only API must reject it.
    Commission/handling fees are not silently added or double-counted here.
    """
    day = pd.Timestamp(date).normalize()
    if pd.isna(day) or not is_main(symbol) or number(notional) < 0:
        raise ValueError('Invalid transfer-fee input')
    if day < pd.Timestamp('2015-08-01') or day > pd.Timestamp('2026-11-05'):
        raise ValueError('Transfer-fee date outside primary-verified interval')
    rate = Decimal('.00002') if day < pd.Timestamp('2022-04-29') else Decimal('.00001')
    return money(number(notional)*rate)


class DailyNetCashLedger:
    def __init__(self, initial_cash, calendar, events, lineages=()):
        self.cash = money(initial_cash);self.initial_cash = self.cash
        if self.cash < 0: raise ValueError('Negative capital')
        self.calendar = pd.DatetimeIndex(calendar).normalize()
        if (self.calendar.empty or self.calendar.hasnans or not self.calendar.is_unique or
                not self.calendar.is_monotonic_increasing): raise ValueError('Invalid trading calendar')
        self.events = [validate_cash_event(dict(e)) for e in events]
        if len({e['event_id'] for e in self.events}) != len(self.events): raise ValueError('Duplicate event')
        if len({(e['symbol'], e['record_date'], e['ex_date']) for e in self.events}) != len(self.events):
            raise ValueError('Ambiguous same-date actions')
        for e in self.events:
            day = pd.Timestamp(e['record_date'])
            if self.calendar[0] <= day <= self.calendar[-1] and day not in self.calendar:
                raise ValueError('Record date missing from calendar')
            if day < self.calendar[0]: raise ValueError('Earlier entitlement history not supplied')
        self.lineages = deepcopy(list(lineages));seen = set()
        for e in self.lineages:
            codes = [e['old_symbol'], e['new_symbol']]
            if (e.get('primary_verified') is not True or e.get('quantity_unchanged') is not True or
                    e.get('tax_holding_period_continues') is not True or
                    len(set(codes)) != 2 or seen.intersection(codes)):
                raise ValueError('Unsupported/unverified code continuity')
            effective, announced = pd.to_datetime([e['effective_date'], e['announcement_date']])
            if pd.isna(effective) or pd.isna(announced) or announced > effective:
                raise ValueError('Invalid code-change dates')
            seen.update(codes)
        self.physical_lots, self.tax_lots, self.claims, self.receipts = [], [], [], []
        self.receipt_ids = set();self.day = None;self.closed = True;self.open_quantities = {}

    def _record(self, kind, amount=ZERO, **info):
        self.receipts.append(dict(date=str(self.day.date()), kind=kind,
            cash_delta=str(money(amount)), **info))

    def quantities(self, lots):
        return {s:sum(l['quantity'] for l in lots if l['symbol'] == s) for s in {l['symbol'] for l in lots}}

    def active_symbol(self, symbol):
        for e in self.lineages:
            if symbol == e['old_symbol'] and self.day >= pd.Timestamp(e['effective_date']):
                return e['new_symbol']
        return symbol

    def _trade_symbol(self, symbol):
        if not is_main(symbol): raise ValueError('Only main-board A shares supported')
        for e in self.lineages:
            day = pd.Timestamp(e['effective_date'])
            if ((symbol == e['old_symbol'] and self.day >= day) or
                    (symbol == e['new_symbol'] and self.day < day)):
                raise ValueError('Security code outside primary effective interval')

    def on_open(self, date):
        day = pd.Timestamp(date).normalize()
        if day not in self.calendar or not self.closed: raise ValueError('Missing close/calendar')
        if self.day is not None:
            i = self.calendar.get_loc(self.day)
            if i+1 >= len(self.calendar) or self.calendar[i+1] != day: raise ValueError('Skipped session')
        self.day = day;self.closed = False
        for e in self.lineages:
            if day == pd.Timestamp(e['effective_date']):
                for lot in self.physical_lots+self.tax_lots:
                    if lot['symbol'] == e['old_symbol']: lot['symbol'] = e['new_symbol']
                self._record('code_continuity', old_symbol=e['old_symbol'], new_symbol=e['new_symbol'],
                    original_acquisition_dates_preserved=True)
        self.open_quantities = self.quantities(self.physical_lots)
        for claim in self.claims:
            if not claim['active'] and day >= pd.Timestamp(claim['event']['ex_date']):
                claim['active'] = True
                if not claim['event'].get('pure_premium_transfer'):
                    self._record('dividend_receivable', event_id=claim['event']['event_id'], gross=str(claim['gross']))

    def _trading(self):
        if self.day is None or self.closed: raise ValueError('Not in open session')

    def buy(self, symbol, quantity, price, fees=0):
        self._trading();self._trade_symbol(symbol)
        if int(quantity) != quantity or quantity <= 0 or quantity % 100: raise ValueError('Buy requires round lots')
        price, fees = number(price), money(fees)
        if price <= 0 or fees < 0: raise ValueError('Invalid price/fees')
        cost = money(quantity*price+fees)
        if cost > self.available_cash(): raise ValueError('Insufficient spendable cash')
        self.cash -= cost
        self.physical_lots.append(dict(symbol=symbol, acquired=self.day, quantity=int(quantity)))
        self._record('buy', -cost, symbol=symbol, quantity=int(quantity), price=str(price), fees=str(fees))

    def sell(self, symbol, quantity, price, fees=0):
        self._trading();self._trade_symbol(symbol)
        total = sum(l['quantity'] for l in self.physical_lots if l['symbol'] == symbol)
        if int(quantity) != quantity or quantity <= 0 or quantity > total or (quantity % 100 and quantity != total):
            raise ValueError('Invalid sell quantity')
        left = int(quantity);allocations = []
        for lot in self.physical_lots:
            if lot['symbol'] != symbol or lot['acquired'] >= self.day: continue
            q = min(left, lot['quantity'])
            if q: allocations.append((lot, q));left -= q
            if not left: break
        if left: raise ValueError('T+1: insufficient sellable shares')
        price, fees = number(price), money(fees)
        if price <= 0 or fees < 0: raise ValueError('Invalid price/fees')
        proceeds = money(quantity*price-fees)
        if self.cash+proceeds < 0: raise ValueError('Negative cash')
        for lot, q in allocations: lot['quantity'] -= q
        self.cash += proceeds
        self._record('sell', proceeds, symbol=symbol, quantity=int(quantity), price=str(price), fees=str(fees))

    def on_close(self):
        self._trading()
        # Work on copies: unsupported tax disposition must not partly settle a day.
        lots, claims = deepcopy((self.tax_lots, self.claims))
        closing = self.quantities(self.physical_lots);net_receipts = []
        for symbol in sorted(set(closing) | set(self.open_quantities)):
            net = closing.get(symbol, 0)-self.open_quantities.get(symbol, 0)
            if net > 0:
                lots.append(dict(id=len(lots), symbol=symbol, acquired=self.day, quantity=net))
            elif net < 0:
                left = -net
                for lot in lots:
                    if lot['symbol'] != symbol or not lot['quantity']: continue
                    q = min(left, lot['quantity'])
                    for claim in claims:
                        if claim['lot_id'] != lot['id']: continue
                        entitled = min(q, claim['remaining_qty'])
                        if not entitled: continue
                        if (self.day-lot['acquired']).days > 28:
                            raise ValueError('Tax disposal beyond verified short-term scope')
                        claim['remaining_qty'] -= entitled
                        claim['locked_tax'] += money(number(claim['event']['cash_per_share'])*entitled*Decimal('.20'))
                    lot['quantity'] -= q;left -= q
                    if not left: break
                if left: raise ValueError('Tax-lot shares do not reconcile')
            if net:
                net_receipts.append(dict(symbol=symbol, net_quantity=net))
        if {k:v for k,v in self.quantities(lots).items() if v} != {k:v for k,v in closing.items() if v}:
            raise ValueError('Physical and tax quantities differ')
        for e in self.events:
            if pd.Timestamp(e['record_date']) != self.day: continue
            for lot in lots:
                if lot['symbol'] != self.active_symbol(e['symbol']) or not lot['quantity']: continue
                claims.append(dict(event=e, lot_id=lot['id'], original_qty=lot['quantity'],
                    remaining_qty=lot['quantity'], gross=money(number(e['cash_per_share'])*lot['quantity']),
                    locked_tax=ZERO, tax_paid=ZERO, active=False, paid=False))
        self.tax_lots, self.claims = lots, claims
        for info in net_receipts: self._record('daily_net_tax_position', **info)
        for claim in self.claims:
            e = claim['event']
            if claim['active'] and not claim['paid'] and self.day >= pd.Timestamp(e['pay_date']):
                self.cash += claim['gross'];claim['paid'] = True
                self._record('cash_dividend', claim['gross'], event_id=e['event_id'],
                    scheduled_date=e['pay_date'], credit_timing='conservative_session_close')
        self.closed = True

    def tax_reserve(self):
        return sum((money(number(c['event']['cash_per_share'])*c['remaining_qty']*Decimal('.20'))+
            c['locked_tax']-c['tax_paid'] for c in self.claims if c['active']), ZERO)

    def available_cash(self):
        return max(ZERO, self.cash-self.tax_reserve())

    def debit_tax(self, amount, receipt_id):
        self._trading();amount = money(amount)
        locked = sum((c['locked_tax']-c['tax_paid'] for c in self.claims), ZERO)
        if not receipt_id or receipt_id in self.receipt_ids or amount <= 0 or amount > locked or amount > self.cash:
            raise ValueError('Invalid/duplicate tax debit receipt')
        left = amount
        for c in self.claims:
            q = min(left, c['locked_tax']-c['tax_paid']);c['tax_paid'] += q;left -= q
            if not left: break
        self.cash -= amount;self.receipt_ids.add(receipt_id)
        self._record('tax_debit', -amount, receipt_id=receipt_id)

    def snapshot(self, raw_prices):
        if not self.closed or self.day is None: raise ValueError('Snapshot requires completed settlement')
        shares = self.quantities(self.physical_lots);value = ZERO
        for symbol, quantity in shares.items():
            if not quantity: continue
            p = number(raw_prices[symbol])
            if p <= 0: raise ValueError('Invalid raw mark')
            value += quantity*p
        receivable = sum((c['gross'] for c in self.claims if c['active'] and not c['paid']), ZERO)
        reserve = self.tax_reserve()
        uncertain = any(c['active'] and c['remaining_qty'] and
            (self.day-self.tax_lots[c['lot_id']]['acquired']).days > 28 for c in self.claims)
        return dict(date=str(self.day.date()), cash=str(self.cash), available_cash=str(self.available_cash()),
            physical_shares=shares, tax_shares=self.quantities(self.tax_lots),
            stock_value=str(money(value)), dividend_receivable=str(receivable),
            dividend_tax_reserve=str(reserve), tax_reserve_is_upper_bound=bool(uncertain),
            locked_tax=str(sum((c['locked_tax']-c['tax_paid'] for c in self.claims), ZERO)),
            nav_cny=str(money(self.cash+value+receivable-reserve)),
            tax_basis='single_account_single_custodian_daily_net_FIFO',
            credit_timing='pay_date_close_conservative_not_verified_intraday',
            rounding='per_claim_cent_half_up_scenario_not_broker_reconciled')
