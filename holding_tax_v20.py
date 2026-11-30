"""Natural-period cash-dividend scenarios, single unrestricted personal account.

Physical T+1 operations reuse v7. Tax transfers use settled daily-net FIFO.
Actual custody, rounding and broker debit timing are not inferred.
"""
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
import re

import pandas as pd

from cash_settlement import ZERO, money, number
from settlement_v7 import DailyNetCashLedger


def holding_tier(acquired,disposal):
    a,d = pd.to_datetime([acquired,disposal],errors='coerce',format='ISO8601').normalize()
    if pd.isna(a) or pd.isna(d) or d < a: raise ValueError('Invalid holding clocks')
    if d <= a+pd.DateOffset(months=1): return 'SHORT'
    if a.month == 2 and a.day == 29:
        # The acquired date has no counterpart in the next year. The retrieved
        # rules do not settle March 1; keep that single uncertain boundary open.
        last = pd.Timestamp(a.year+1,2,28)
        if d == last+pd.Timedelta(days=1): raise ValueError('LEAP_DAY_YEAR_BOUNDARY_UNVERIFIED')
        anniversary = last
    else: anniversary = a+pd.DateOffset(years=1)
    return 'MEDIUM' if d <= anniversary else 'LONG'


def regime_for(record_date):
    d = pd.Timestamp(record_date)
    if pd.isna(d) or d <= pd.Timestamp('2013-01-01'): raise ValueError('Outside verified cash-tax regime')
    if d == pd.Timestamp('2015-09-08'): raise ValueError('POLICY_CUTOFF_RECORD_DATE_UNVERIFIED')
    return 'legacy' if d < pd.Timestamp('2015-09-08') else 'modern'


def validate_event(event):
    e = dict(event)
    needed = ['event_id','symbol','announcement_date','record_date','ex_date','pay_date',
              'cash_per_share','bonus_per_share','transfer_per_share','primary_verified','primary_sha256']
    if any(k not in e for k in needed) or e['primary_verified'] is not True:
        raise ValueError('Unverified cash event')
    if not re.fullmatch('[0-9a-f]{64}',e['primary_sha256']): raise ValueError('Missing primary fingerprint')
    dates = pd.to_datetime([e[k] for k in ['announcement_date','record_date','ex_date','pay_date']],errors='coerce').normalize()
    a,r,x,p = dates
    if any(pd.isna(d) for d in dates) or not a <= r < x <= p: raise ValueError('Invalid cash clocks')
    if number(e['cash_per_share']) <= 0 or any(number(e[k]) != 0 for k in ['bonus_per_share','transfer_per_share']):
        raise ValueError('Only positive pure cash supported')
    regime = regime_for(r)
    if e.get('tax_conflict',False) is not False: raise ValueError('Conflicting cash tax terms')
    if e.get('literal_cash_coefficients') and regime != 'legacy':
        raise ValueError('Published cash coefficients require the legacy tax regime')
    if regime == 'legacy':
        if any(e.get(k) in [None,''] for k in ['announced_net_cash_per_share','announced_short_supplement_per_old_share']):
            raise ValueError('LEGACY_ANNOUNCED_WITHHOLDING_TERMS_UNVERIFIED')
        gross = number(e['cash_per_share'])
        expected = (gross*Decimal('.95'), gross*Decimal('.15'))
        announced = (number(e['announced_net_cash_per_share']),
                     number(e['announced_short_supplement_per_old_share']))
        if e.get('literal_cash_coefficients'):
            if e.get('issuer_rounded_net_cash'):
                net = expected[0].quantize(announced[0], rounding=ROUND_HALF_UP)
                if net != announced[0]:
                    raise ValueError('Published legacy cash coefficients do not reconcile')
                expected = (net, expected[1])
            # Earlier notices print six decimal places per ten shares. The
            # difference of two displayed amounts can vary by two units.
            unit = Decimal('.0000001')
            expected += (gross*Decimal('.05'),)
            announced += (number(e['announced_medium_supplement_per_old_share']),)
            if any(value <= ZERO or value != value.quantize(unit) or abs(value-target) > 2*unit
                   for value, target in zip(announced, expected, strict=True)):
                raise ValueError('Published legacy cash coefficients do not reconcile')
        elif announced != expected:
            raise ValueError('Announced legacy net/supplement conflicts with 5%/15%')
    for k,d in zip(['announcement_date','record_date','ex_date','pay_date'],dates): e[k] = str(d.date())
    return e


def supplement_rate(event,acquired,day):
    tier = holding_tier(acquired,day);legacy = regime_for(event['record_date']) == 'legacy'
    total = {'SHORT':Decimal('.20'),'MEDIUM':Decimal('.10'),'LONG':Decimal('.05') if legacy else ZERO}[tier]
    return total-(Decimal('.05') if legacy else ZERO)


def dividend_supplement(event, quantity, rate):
    if event.get('literal_cash_coefficients') and rate:
        term = ('announced_short_supplement_per_old_share' if rate == Decimal('.15')
                else 'announced_medium_supplement_per_old_share')
        return money(number(event[term])*quantity)
    return money(number(event['cash_per_share'])*quantity*rate)


def dividend_cash_amounts(event, quantity):
    gross = money(number(event['cash_per_share'])*quantity)
    if event.get('literal_cash_coefficients') or event.get('literal_mixed_coefficients'):
        net = money(number(event['announced_net_cash_per_share'])*quantity)
        return gross, gross-net, net
    upfront = (money(number(event['cash_per_share'])*quantity*Decimal('.05'))
               if regime_for(event['record_date']) == 'legacy' else ZERO)
    return gross, upfront, gross-upfront


class HoldingCashLedger(DailyNetCashLedger):
    def __init__(self,capital,sessions,events):
        super().__init__(capital,sessions,[])
        self.events = [validate_event(e) for e in events];self.tax_disposals = []
        if len({e['event_id'] for e in self.events}) != len(self.events) or len({(e['symbol'],e['record_date'],e['ex_date']) for e in self.events}) != len(self.events):
            raise ValueError('Duplicate cash event')
        for e in self.events:
            r = pd.Timestamp(e['record_date'])
            if r < self.calendar[0] or (r <= self.calendar[-1] and r not in self.calendar):
                raise ValueError('Earlier/missing entitlement session')

    def on_close(self):
        self._trading();lots,claims = deepcopy((self.tax_lots,self.claims));decisions = [];net_receipts = []
        closing = self.quantities(self.physical_lots)
        for symbol in sorted(set(closing)|set(self.open_quantities)):
            net = closing.get(symbol,0)-self.open_quantities.get(symbol,0)
            if net > 0: lots.append(dict(id=len(lots),symbol=symbol,acquired=self.day,quantity=net))
            elif net < 0:
                left = -net
                for lot in lots:
                    if lot['symbol'] != symbol or not lot['quantity']: continue
                    q = min(left,lot['quantity'])
                    for c in claims:
                        if c['lot_id'] != lot['id']: continue
                        affected = min(q,c['remaining_qty'])
                        if not affected: continue
                        rate = supplement_rate(c['event'],lot['acquired'],self.day)
                        amount = dividend_supplement(c['event'], affected, rate)
                        c['remaining_qty'] -= affected;c['locked_tax'] += amount
                        decisions.append(dict(event_id=c['event']['event_id'],acquired=str(lot['acquired'].date()),
                            disposal=str(self.day.date()),quantity=affected,tier=holding_tier(lot['acquired'],self.day),
                            supplement_rate=str(rate),tax_reserve_locked_cny=str(amount),actual_broker_debit=False))
                    lot['quantity'] -= q;left -= q
                    if not left: break
                if left: raise ValueError('Unreconciled tax shares')
            if net: net_receipts.append(dict(symbol=symbol,net_quantity=net))
        if {s:q for s,q in self.quantities(lots).items() if q} != {s:q for s,q in closing.items() if q}:
            raise ValueError('Physical and tax quantities differ')
        for e in self.events:
            if pd.Timestamp(e['record_date']) != self.day: continue
            for lot in lots:
                if lot['symbol'] != e['symbol'] or not lot['quantity']: continue
                gross, upfront, net = dividend_cash_amounts(e, lot['quantity'])
                claims.append(dict(event=e,lot_id=lot['id'],original_qty=lot['quantity'],remaining_qty=lot['quantity'],gross=gross,
                    upfront_tax=upfront,net_cash=net,locked_tax=ZERO,tax_paid=ZERO,active=False,paid=False))
        self.tax_lots,self.claims = lots,claims;self.tax_disposals.extend(decisions)
        for r in net_receipts: self._record('daily_net_tax_position',**r)
        for c in self.claims:
            e = c['event']
            if c['active'] and not c['paid'] and self.day >= pd.Timestamp(e['pay_date']):
                self.cash += c['net_cash'];c['paid'] = True
                info = dict(event_id=e['event_id'],scheduled_date=e['pay_date'],credit_timing='conservative_session_close')
                if regime_for(e['record_date']) == 'legacy':
                    info.update(gross=str(c['gross']),upfront_withholding=str(c['upfront_tax']),withholding_is_scenario_not_account_receipt=True)
                self._record('cash_dividend',c['net_cash'],**info)
        self.closed = True

    def pending_rate(self,claim):
        try: return supplement_rate(claim['event'],self.tax_lots[claim['lot_id']]['acquired'],self.day)
        except ValueError as exc:
            if str(exc) != 'LEAP_DAY_YEAR_BOUNDARY_UNVERIFIED': raise
            return Decimal('.05') if regime_for(claim['event']['record_date']) == 'legacy' else Decimal('.10')

    def tax_reserve(self):
        return sum((dividend_supplement(c['event'], c['remaining_qty'], self.pending_rate(c))+
            c['locked_tax']-c['tax_paid'] for c in self.claims if c['active']),ZERO)

    def snapshot(self,raw_prices):
        value = super().snapshot(raw_prices)
        pending = sum((c['upfront_tax'] for c in self.claims if c['active'] and not c['paid']),ZERO)
        value['dividend_receivable'] = str(number(value['dividend_receivable'])-pending)
        value['nav_cny'] = str(money(number(value['nav_cny'])-pending))
        value.update(tax_policy='natural_month_year_by_record_date_daily_net_FIFO',
            upfront_withholding_scenario_cny=str(sum((c['upfront_tax'] for c in self.claims if c['active']),ZERO)),
            tax_reserve_is_upper_bound=any(c['active'] and c['remaining_qty'] > 0 for c in self.claims),
            reserve_basis='liability_if_disposed_today_upper_bound_for_future_disposal',actual_broker_tax_debits_verified=False)
        return value
