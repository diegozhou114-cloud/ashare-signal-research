"""Physical-share cash-dividend ledger. No HFQ rebasing or invented tax debits.

First verified scope: mainland individual, cash-only implemented dividends after
2015-09-08, taxed transfers within28 calendar days (safely inside one month).
Longer tax periods, rights, bonus shares and fractional allocation fail closed.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import re

import pandas as pd

ZERO = Decimal('0')


def number(value):
    try:x = Decimal(str(value))
    except InvalidOperation as exc:raise ValueError('Unknown cash/price') from exc
    if not x.is_finite():raise ValueError('Nonfinite cash/price')
    return x


def money(value):
    return number(value).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)


def validate_cash_event(event):
    needed = ['event_id','symbol','record_date','ex_date','pay_date','announcement_date',
              'cash_per_share','bonus_per_share','transfer_per_share','primary_verified','primary_sha256']
    if any(k not in event for k in needed) or event['primary_verified'] is not True:
        raise ValueError('Unverified corporate action')
    if not isinstance(event['primary_sha256'],str) or not re.fullmatch('[0-9a-f]{64}',event['primary_sha256']):
        raise ValueError('Missing primary receipt fingerprint')
    a,r,x,p = pd.DatetimeIndex(pd.to_datetime([event[k] for k in
                           ['announcement_date','record_date','ex_date','pay_date']],errors='coerce')).normalize()
    if any(pd.isna(d) for d in [a,r,x,p]) or not a<=r<x<=p:
        raise ValueError('Invalid corporate action dates')
    if x<pd.Timestamp('2015-09-08'):raise ValueError('Pre2015 withholding not implemented')
    if number(event['bonus_per_share'])!=0 or number(event['transfer_per_share'])!=0:
        raise ValueError('Share action requires verified allocation and tradable date')
    if number(event['cash_per_share'])<=0:raise ValueError('Invalid cash dividend')
    for k,d in zip(['announcement_date','record_date','ex_date','pay_date'],[a,r,x,p]):
        event[k]=str(d.date())
    return event


class CashDividendLedger:
    def __init__(self, initial_cash, calendar, events):
        self.cash = money(initial_cash)
        if self.cash<0:raise ValueError('Negative capital')
        self.initial_cash = self.cash
        self.calendar = pd.DatetimeIndex(calendar).normalize()
        if not self.calendar.is_unique or not self.calendar.is_monotonic_increasing:
            raise ValueError('Invalid trading calendar')
        self.events = [validate_cash_event(dict(e)) for e in events]
        if self.calendar.hasnans or self.calendar.empty:raise ValueError('Invalid trading calendar')
        for e in self.events:
            record=pd.Timestamp(e['record_date'])
            if self.calendar[0]<=record<=self.calendar[-1] and record not in self.calendar:
                raise ValueError('Record date missing from trading calendar')
        if len({e['event_id'] for e in self.events})!=len(self.events):raise ValueError('Duplicate event')
        if len({(e['symbol'],e['record_date'],e['ex_date']) for e in self.events})!=len(self.events):
            raise ValueError('Ambiguous same-date corporate actions')
        self.lots,self.claims,self.receipts = [],[],[]
        self.day,self.closed = None,True
        self.receipt_ids = set()

    def _record(self, kind, amount=ZERO, **info):
        self.receipts.append(dict(date=str(self.day.date()),kind=kind,cash_delta=str(money(amount)),**info))

    def on_open(self, date):
        d = pd.Timestamp(date).normalize()
        if d not in self.calendar or not self.closed:raise ValueError('Missing previous close/calendar')
        if self.day is not None:
            i = self.calendar.get_loc(self.day)
            if i+1>=len(self.calendar) or self.calendar[i+1]!=d:raise ValueError('Skipped trading session')
        self.day,self.closed = d,False
        for claim in self.claims:
            e=claim['event']
            if not claim['active'] and d>=pd.Timestamp(e['ex_date']):
                claim['active']=True
                self._record('dividend_receivable',event_id=e['event_id'],gross=str(claim['gross']))

    def _trading(self):
        if self.day is None or self.closed:raise ValueError('Not in an open session')

    def buy(self, symbol, quantity, price, fees=0):
        self._trading()
        if int(quantity)!=quantity or quantity<=0 or quantity%100:raise ValueError('Buy requires100-share lots')
        p,f=number(price),money(fees)
        if p<=0 or f<0:raise ValueError('Invalid price/fees')
        cost=money(quantity*p+f)
        if cost>self.available_cash():raise ValueError('Insufficient spendable cash')
        self.cash-=cost
        lot=dict(id=len(self.lots),symbol=symbol,acquired=self.day,quantity=int(quantity))
        self.lots.append(lot)
        self._record('buy',-cost,symbol=symbol,quantity=int(quantity),price=str(p),fees=str(f))
        return lot['id']

    def sell(self, symbol, quantity, price, fees=0):
        self._trading()
        total=sum(l['quantity'] for l in self.lots if l['symbol']==symbol)
        if int(quantity)!=quantity or quantity<=0 or quantity>total or (quantity%100 and quantity!=total):
            raise ValueError('Invalid sell quantity/odd-lot disposal')
        remaining=int(quantity);allocations=[]
        for lot in self.lots:
            if lot['symbol']!=symbol or lot['quantity']==0:continue
            if lot['acquired']>=self.day:continue
            q=min(remaining,lot['quantity'])
            if q:allocations.append((lot,q));remaining-=q
            if remaining==0:break
        if remaining:raise ValueError('T+1: insufficient sellable shares')
        p,f=number(price),money(fees)
        if p<=0 or f<0:raise ValueError('Invalid price/fees')
        changes=[]
        for lot,q in allocations:
            for claim in self.claims:
                if claim['lot_id']!=lot['id']:continue
                entitled=min(q,claim['remaining_qty'])
                if not entitled:continue
                days=(self.day-lot['acquired']).days
                if days>28:
                    raise ValueError('Holding-period tax beyond verified short-term scope')
                tax=money(number(claim['event']['cash_per_share'])*entitled*Decimal('.20'))
                changes.append((claim,entitled,tax))
        proceeds=money(quantity*p-f)
        if self.cash+proceeds<0:raise ValueError('Negative cash after fees')
        # Validate the entire transfer before modifying lots, tax or cash.
        for claim,q,tax in changes:
            claim['remaining_qty']-=q;claim['locked_tax']+=tax
        for lot,q in allocations:lot['quantity']-=q
        self.cash+=proceeds
        self._record('sell',proceeds,symbol=symbol,quantity=int(quantity),price=str(p),fees=str(f))

    def on_close(self):
        self._trading()
        for e in self.events:
            if pd.Timestamp(e['record_date'])!=self.day:continue
            for lot in self.lots:
                if lot['symbol']!=e['symbol'] or lot['quantity']==0:continue
                self.claims.append(dict(event=e,lot_id=lot['id'],original_qty=lot['quantity'],
                        remaining_qty=lot['quantity'],gross=money(number(e['cash_per_share'])*lot['quantity']),
                        locked_tax=ZERO,tax_paid=ZERO,active=False,paid=False))
        # A payment DATE does not establish cash available at that day's open.
        # Conservatively credit at close (next observed close for non-sessions).
        for claim in self.claims:
            e=claim['event']
            if claim['active'] and not claim['paid'] and self.day>=pd.Timestamp(e['pay_date']):
                self.cash+=claim['gross'];claim['paid']=True
                self._record('cash_dividend',claim['gross'],event_id=e['event_id'],
                             scheduled_date=e['pay_date'],credit_timing='conservative_session_close')
        self.closed=True

    def tax_reserve(self):
        # Reserve is NOT a fabricated debit. For unverified long holding periods it
        # remains a20% upper bound and snapshots explicitly flag that uncertainty.
        return sum((money(number(c['event']['cash_per_share'])*c['remaining_qty']*Decimal('.20'))+
                    c['locked_tax']-c['tax_paid'] for c in self.claims if c['active']),ZERO)

    def available_cash(self):
        return max(ZERO,self.cash-self.tax_reserve())

    def debit_tax(self, amount, receipt_id):
        self._trading()
        amount=money(amount)
        locked=sum((c['locked_tax']-c['tax_paid'] for c in self.claims),ZERO)
        if not receipt_id or receipt_id in self.receipt_ids or amount<=0 or amount>locked or amount>self.cash:
            raise ValueError('Invalid/duplicate tax debit receipt')
        remaining=amount
        for c in self.claims:
            q=min(remaining,c['locked_tax']-c['tax_paid']);c['tax_paid']+=q;remaining-=q
            if remaining==0:break
        self.cash-=amount;self.receipt_ids.add(receipt_id)
        self._record('tax_debit',-amount,receipt_id=receipt_id)

    def snapshot(self, raw_prices):
        value=ZERO
        for lot in self.lots:
            if lot['quantity']:
                p=number(raw_prices[lot['symbol']])
                if p<=0:raise ValueError('Invalid raw mark')
                value+=p*lot['quantity']
        receivable=sum((c['gross'] for c in self.claims if c['active'] and not c['paid']),ZERO)
        reserve=self.tax_reserve()
        uncertain=any(c['active'] and c['remaining_qty'] and
                      (self.day-self.lots[c['lot_id']]['acquired']).days>28 for c in self.claims)
        return dict(date=str(self.day.date()),cash=str(self.cash),available_cash=str(self.available_cash()),
                    physical_shares={s:sum(l['quantity'] for l in self.lots if l['symbol']==s)
                                     for s in {l['symbol'] for l in self.lots}},
                    stock_value=str(money(value)),dividend_receivable=str(receivable),
                    dividend_tax_reserve=str(reserve),tax_reserve_is_upper_bound=uncertain,
                    nav_cny=str(money(self.cash+value+receivable-reserve)),
                    dividend_credit_timing='pay_date_close_conservative_not_verified_intraday',
                    no_tax_debit_date_invented=True)
