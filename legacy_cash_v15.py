"""Old natural-person cash-only tax: 5% upfront, 15% short-term supplement.

A fixed-exposure research ledger. No custody, historical brokerage debits,
share distributions or full-model qualification are inferred.
"""
from copy import deepcopy
from decimal import Decimal
import re

import pandas as pd

from cash_settlement import ZERO, money, number
from settlement_v7 import DailyNetCashLedger


def validate_legacy_event(event):
    e = dict(event)
    if (e.get('primary_verified') is not True or e.get('tax_conflict') is not False or
            not re.fullmatch('[0-9a-f]{64}',e.get('primary_sha256',''))):
        raise ValueError('Unverified/conflicting legacy cash terms')
    dates = pd.to_datetime([e[k] for k in ['announcement_date','record_date','ex_date','pay_date']],errors='coerce')
    a,r,x,p = dates
    if any(pd.isna(d) for d in dates) or not a <= r < x <= p or not pd.Timestamp('2013-01-01') <= x < pd.Timestamp('2015-09-08'):
        raise ValueError('Invalid legacy tax clocks')
    gross = number(e['cash_per_share'])
    if gross <= 0 or any(number(e[k]) != 0 for k in ['bonus_per_share','transfer_per_share']):
        raise ValueError('Only legacy pure cash is supported')
    if (number(e['announced_net_cash_per_share']) != gross*Decimal('.95') or
            number(e['announced_short_supplement_per_old_share']) != gross*Decimal('.15')):
        raise ValueError('Announced net/supplement does not support 5%/15%')
    for k,d in zip(['announcement_date','record_date','ex_date','pay_date'],dates): e[k] = str(d.date())
    return e


def legacy_fees(day,symbol,quantity,price,side):
    """Only historical SZ turnover schedule proven by the 2012 and 2015 notices."""
    date = pd.Timestamp(day)
    if not symbol.startswith('sz'): raise ValueError('SH historical face value/broker retained fee/minimum unresolved')
    if not pd.Timestamp('2012-09-01') <= date < pd.Timestamp('2015-08-01'):
        raise ValueError('Outside primary historical SZ fee interval')
    if side not in ['buy','sell']: raise ValueError('Invalid order side')
    notional = money(number(quantity)*number(price))
    if notional <= 0: raise ValueError('Invalid trade notional')
    commission = money(max(Decimal('5'),notional*Decimal('.0003')))
    transfer = money(notional*Decimal('.0000255'))
    stamp = money(notional*Decimal('.001')) if side == 'sell' else ZERO
    return money(commission+transfer+stamp)


class LegacyCashLedger(DailyNetCashLedger):
    def __init__(self,capital,sessions,events):
        super().__init__(capital,sessions,[])
        self.events = [validate_legacy_event(e) for e in events]
        if len({(e['symbol'],e['record_date'],e['ex_date']) for e in self.events}) != len(self.events) or len({e['event_id'] for e in self.events}) != len(self.events):
            raise ValueError('Duplicate legacy event')
        for e in self.events:
            r = pd.Timestamp(e['record_date'])
            if r < self.calendar[0] or (r <= self.calendar[-1] and r not in self.calendar):
                raise ValueError('Earlier/missing legacy record session')

    def on_close(self):
        self._trading()
        lots,claims = deepcopy((self.tax_lots,self.claims))
        closing = self.quantities(self.physical_lots);net_receipts = []
        for symbol in sorted(set(closing)|set(self.open_quantities)):
            net = closing.get(symbol,0)-self.open_quantities.get(symbol,0)
            if net > 0: lots.append(dict(id=len(lots),symbol=symbol,acquired=self.day,quantity=net))
            elif net < 0:
                left = -net
                for lot in lots:
                    if lot['symbol'] != symbol or not lot['quantity']: continue
                    q = min(left,lot['quantity'])
                    for claim in claims:
                        if claim['lot_id'] != lot['id']: continue
                        entitled = min(q,claim['remaining_qty'])
                        if not entitled: continue
                        if (self.day-lot['acquired']).days > 28: raise ValueError('Legacy supplement beyond verified 28-day scope')
                        claim['remaining_qty'] -= entitled
                        claim['locked_tax'] += money(number(claim['event']['cash_per_share'])*entitled*Decimal('.15'))
                    lot['quantity'] -= q;left -= q
                    if not left: break
                if left: raise ValueError('Unreconciled legacy tax lots')
            if net: net_receipts.append(dict(symbol=symbol,net_quantity=net))
        if {k:v for k,v in self.quantities(lots).items() if v} != {k:v for k,v in closing.items() if v}:
            raise ValueError('Physical/legacy tax shares differ')
        for e in self.events:
            if pd.Timestamp(e['record_date']) != self.day: continue
            for lot in lots:
                if lot['symbol'] != e['symbol'] or not lot['quantity']: continue
                gross = money(number(e['cash_per_share'])*lot['quantity'])
                upfront = money(number(e['cash_per_share'])*lot['quantity']*Decimal('.05'))
                claims.append(dict(event=e,lot_id=lot['id'],original_qty=lot['quantity'],remaining_qty=lot['quantity'],
                    gross=gross,upfront_tax=upfront,net_cash=gross-upfront,locked_tax=ZERO,tax_paid=ZERO,active=False,paid=False))
        self.tax_lots,self.claims = lots,claims
        for info in net_receipts: self._record('daily_net_tax_position',**info)
        for c in self.claims:
            if c['active'] and not c['paid'] and self.day >= pd.Timestamp(c['event']['pay_date']):
                self.cash += c['net_cash'];c['paid'] = True
                self._record('cash_dividend',c['net_cash'],event_id=c['event']['event_id'],gross=str(c['gross']),
                    upfront_withholding=str(c['upfront_tax']),scheduled_date=c['event']['pay_date'],
                    credit_timing='conservative_session_close',withholding_is_scenario_not_account_receipt=True)
        self.closed = True

    def tax_reserve(self):
        return sum((money(number(c['event']['cash_per_share'])*c['remaining_qty']*Decimal('.15'))+
            c['locked_tax']-c['tax_paid'] for c in self.claims if c['active']),ZERO)

    def snapshot(self,raw_prices):
        value = super().snapshot(raw_prices)
        upfront_pending = sum((c['upfront_tax'] for c in self.claims if c['active'] and not c['paid']),ZERO)
        value['dividend_receivable'] = str(number(value['dividend_receivable'])-upfront_pending)
        value['nav_cny'] = str(money(number(value['nav_cny'])-upfront_pending))
        value['upfront_withholding_scenario_cny'] = str(sum((c['upfront_tax'] for c in self.claims if c['active']),ZERO))
        value['tax_policy'] = 'pre2015_upfront5pct_supplement15pct_within28days'
        return value
