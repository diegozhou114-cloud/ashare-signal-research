"""Literal issuer-coefficient mixed dividends in a deliberately bounded domain.

New-share tax age remains unknown. Only full short-term liquidation is
supported; another entitlement while those shares remain needs more evidence.
"""
from copy import deepcopy
import re

import pandas as pd

from cash_settlement import ZERO, money, number
from holding_tax_v20 import dividend_cash_amounts, dividend_supplement, holding_tier, regime_for, supplement_rate
from physical_replay_v36 import SimulationLedger as CashSimulationLedger


def validate_mixed(event):
    e = dict(event)
    required = ['event_id', 'symbol', 'announcement_date', 'record_date', 'ex_date', 'pay_date',
        'credit_date', 'first_trading_date', 'cash_per_share', 'bonus_per_share', 'transfer_per_share',
        'announced_net_cash_per_share', 'announced_short_supplement_per_old_share',
        'announced_medium_supplement_per_old_share', 'primary_sha256']
    if any(e.get(k) in (None, '') for k in required) or e.get('primary_verified') is not True:
        raise ValueError('Unverified mixed terms')
    if not re.fullmatch('[0-9a-f]{64}', e['primary_sha256']):
        raise ValueError('Missing primary fingerprint')
    clocks = pd.to_datetime([e[k] for k in ['announcement_date', 'record_date', 'ex_date', 'pay_date', 'credit_date', 'first_trading_date']], errors='coerce').normalize()
    a, r, x, p, c, t = clocks
    if any(pd.isna(d) for d in clocks) or not a <= r < x == p == c == t or regime_for(r) != 'legacy':
        raise ValueError('Outside mixed clock scope')
    cash, net = number(e['cash_per_share']), number(e['announced_net_cash_per_share'])
    short, medium = number(e['announced_short_supplement_per_old_share']), number(e['announced_medium_supplement_per_old_share'])
    if not (cash > net > 0 and short > medium > 0 and
            number(e['bonus_per_share']) > 0 and number(e['transfer_per_share']) > 0):
        raise ValueError('Outside mixed amount scope')
    e['literal_mixed_coefficients'] = True
    return e


class MixedSimulationLedger(CashSimulationLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        super().__init__(capital, sessions, cash_events)
        mixed = [validate_mixed(e) for e in mixed_events]
        self.events.extend(mixed)
        if len({e['event_id'] for e in self.events}) != len(self.events) or len({(e['symbol'], e['record_date'], e['ex_date']) for e in self.events}) != len(self.events):
            raise ValueError('Duplicate action')
        for e in mixed:
            for key in ['record_date', 'ex_date']:
                d = pd.Timestamp(e[key])
                if d < self.calendar[0] or (d <= self.calendar[-1] and d not in self.calendar):
                    raise ValueError('Missing mixed calendar')
        self.new_credits, self.mixed_sold_today = [], set()

    def premium_lot_interruption(self, event, lots, closing_quantity):
        symbol = event['symbol']
        quantities = [lot['quantity'] for lot in lots]
        # Record-close claims are generated per daily-net tax lot.
        if (sum(quantities) != closing_quantity
                or self.open_quantities.get(symbol, 0) != closing_quantity):
            return dict(reason='MIXED_SINGLE_LOT_SCOPE_EXCEEDED', symbol=symbol)
        ratio = number(event['transfer_per_share'])
        if any(ratio * qty != int(ratio * qty) for qty in quantities):
            return dict(reason='MIXED_FRACTIONAL_ALLOCATION_UNKNOWN', symbol=symbol)
        cash = [dividend_cash_amounts(event, qty) for qty in quantities]
        total = dividend_cash_amounts(event, closing_quantity)
        if tuple(map(sum, zip(*cash, strict=True))) != total:
            return dict(reason='MIXED_CASH_ROUNDING_SCOPE_EXCEEDED', symbol=symbol)
        return None

    def scope_guard(self, day, clock):
        day = pd.Timestamp(day)
        if clock == 'PRE_OPEN':
            for c in self.claims:
                if (not c['event'].get('literal_mixed_coefficients') or not c['remaining_qty']
                        or c['event'].get('verified_legacy_whole_transfer')):
                    continue
                lot = self.tax_lots[c['lot_id']]
                if holding_tier(lot['acquired'], day) != 'SHORT':
                    return dict(reason='MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN', symbol=c['event']['symbol'])
        else:
            closing = self.quantities(self.physical_lots)
            for e in self.events:
                symbol = e['symbol']
                if pd.Timestamp(e['record_date']) != day or not closing.get(symbol, 0):
                    continue
                lots = [l for l in self.tax_lots if l['symbol'] == symbol and l['quantity']]
                if any(l.get('tax_age_unknown', False) for l in lots):
                    return dict(reason='NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD', symbol=symbol)
                verified_transfer = e.get('verified_legacy_whole_transfer')
                if not e.get('literal_mixed_coefficients') or (verified_transfer and number(e['transfer_per_share']) == 1):
                    continue
                if verified_transfer:
                    issue = self.premium_lot_interruption(e, lots, closing[symbol])
                    if issue:
                        return issue
                    continue
                physical = [l for l in self.physical_lots if l['symbol'] == symbol and l['quantity']]
                if len(physical) != 1 or len(lots) > 1:
                    return dict(reason='MIXED_SINGLE_LOT_SCOPE_EXCEEDED', symbol=symbol)
                for key in ['bonus_per_share', 'transfer_per_share']:
                    q = number(e[key])*closing[symbol]
                    if q != int(q):
                        return dict(reason='MIXED_FRACTIONAL_ALLOCATION_UNKNOWN', symbol=symbol)
                if holding_tier(lots[0]['acquired'] if lots else day, day) != 'SHORT':
                    return dict(reason='MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN', symbol=symbol)
        return None

    @staticmethod
    def sellable(lot, day):
        if lot.get('corporate_action_credit'):
            return pd.Timestamp(lot['first_trading_date']) <= day
        return lot['acquired'] < day

    def on_open(self, day):
        super().on_open(day)
        self.new_credits, self.mixed_sold_today = [], set()
        for c in self.claims:
            e = c['event']
            if not e.get('literal_mixed_coefficients') or pd.Timestamp(e['credit_date']) != self.day:
                continue
            bonus = number(e['bonus_per_share'])*c['original_qty']
            transfer = number(e['transfer_per_share'])*c['original_qty']
            if bonus != int(bonus) or transfer != int(transfer):
                raise ValueError('MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
            q = int(bonus+transfer)
            self.physical_lots.append(dict(symbol=e['symbol'], acquired=self.day, quantity=q,
                corporate_action_credit=True, first_trading_date=e['first_trading_date'], event_id=e['event_id']))
            # None is intentional: no new-share tax age is invented. Updating
            # open_quantities prevents treating this credit as a cash purchase.
            self.tax_lots.append(dict(id=len(self.tax_lots), symbol=e['symbol'], acquired=None,
                quantity=q, tax_age_unknown=True, event_id=e['event_id']))
            self.open_quantities[e['symbol']] = self.open_quantities.get(e['symbol'], 0)+q
            row = dict(symbol=e['symbol'], event_id=e['event_id'], original_qty=c['original_qty'],
                bonus_qty=int(bonus), transfer_qty=int(transfer), quantity=q,
                economic_batch_id=c.get('economic_batch_id'), new_share_tax_age_verified=False)
            self.new_credits.append(row)
            self._record('MIXED_SHARE_CREDIT', **row)

    def mixed_position(self, symbol):
        return any(c['event'].get('literal_mixed_coefficients') and c['event']['symbol'] == symbol and c['remaining_qty'] for c in self.claims)

    def buy(self, symbol, quantity, price, fees=0):
        if symbol in self.mixed_sold_today:
            raise ValueError('MIXED_SAME_DAY_REBUY_UNSUPPORTED')
        super().buy(symbol, quantity, price, fees)

    def sell(self, symbol, quantity, price, fees=0):
        if not self.mixed_position(symbol):
            return super().sell(symbol, quantity, price, fees)
        self._trading()
        total = self.quantities(self.physical_lots).get(symbol, 0)
        if quantity != total or not quantity:
            raise ValueError('MIXED_PARTIAL_LIQUIDATION_UNSUPPORTED')
        lots = [l for l in self.physical_lots if l['symbol'] == symbol and l['quantity']]
        if not all(self.sellable(l, self.day) for l in lots):
            raise ValueError('Mixed T+1/listing clock')
        price, fees = number(price), money(fees)
        if price <= 0 or fees < 0 or self.cash+money(quantity*price-fees) < 0:
            raise ValueError('Invalid sale')
        for lot in lots:
            lot['quantity'] = 0
        proceeds = money(quantity*price-fees)
        self.cash += proceeds
        self.mixed_sold_today.add(symbol)
        self._record('sell', proceeds, symbol=symbol, quantity=quantity, price=str(price), fees=str(fees))

    @staticmethod
    def supplement(claim, acquired, day, quantity):
        if not quantity:
            return ZERO
        e = claim['event']
        if e.get('literal_mixed_coefficients') and not e.get('verified_legacy_whole_transfer'):
            if holding_tier(acquired, day) != 'SHORT':
                raise ValueError('MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')
            return money(number(e['announced_short_supplement_per_old_share'])*quantity)
        return dividend_supplement(e, quantity, supplement_rate(e, acquired, day))

    def on_close(self):
        if not any(e.get('literal_mixed_coefficients') for e in self.events):
            return super().on_close()
        self._trading()
        lots, claims = deepcopy((self.tax_lots, self.claims))
        decisions, net_receipts = [], []
        closing = self.quantities(self.physical_lots)
        for symbol in sorted(set(closing)|set(self.open_quantities)):
            net = closing.get(symbol, 0)-self.open_quantities.get(symbol, 0)
            if net > 0:
                lots.append(dict(id=len(lots), symbol=symbol, acquired=self.day, quantity=net))
            elif net < 0:
                left = -net
                for lot in lots:
                    if lot['symbol'] != symbol or not lot['quantity']:
                        continue
                    q = min(left, lot['quantity'])
                    for c in claims:
                        if c['lot_id'] != lot['id']:
                            continue
                        affected = min(q, c['remaining_qty'])
                        if not affected:
                            continue
                        amount = self.supplement(c, lot['acquired'], self.day, affected)
                        c['remaining_qty'] -= affected
                        c['locked_tax'] += amount
                        info = dict(event_id=c['event']['event_id'], acquired=str(lot['acquired'].date()),
                            disposal=str(self.day.date()), quantity=affected, tier=holding_tier(lot['acquired'], self.day),
                            tax_reserve_locked_cny=str(amount), actual_broker_debit=False)
                        if (c['event'].get('literal_mixed_coefficients') and
                                not c['event'].get('verified_legacy_whole_transfer')):
                            info['announced_supplement_per_old_share'] = c['event']['announced_short_supplement_per_old_share']
                        else:
                            info['supplement_rate'] = str(supplement_rate(c['event'], lot['acquired'], self.day))
                        decisions.append(info)
                    lot['quantity'] -= q
                    left -= q
                    if not left:
                        break
                if left:
                    raise ValueError('Unreconciled tax shares')
            if net:
                net_receipts.append(dict(symbol=symbol, net_quantity=net))
        if {s:q for s,q in self.quantities(lots).items() if q} != {s:q for s,q in closing.items() if q}:
            raise ValueError('Physical and tax quantities differ')
        for e in self.events:
            if pd.Timestamp(e['record_date']) != self.day:
                continue
            for lot in lots:
                if lot['symbol'] != e['symbol'] or not lot['quantity']:
                    continue
                if lot.get('tax_age_unknown'):
                    raise ValueError('NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')
                gross, upfront, net_cash = dividend_cash_amounts(e, lot['quantity'])
                claims.append(dict(event=e, lot_id=lot['id'], original_qty=lot['quantity'], remaining_qty=lot['quantity'],
                    gross=gross, upfront_tax=upfront, net_cash=net_cash, locked_tax=ZERO, tax_paid=ZERO, active=False, paid=False))
        self.tax_lots, self.claims = lots, claims
        self.tax_disposals.extend(decisions)
        for row in net_receipts:
            self._record('daily_net_tax_position', **row)
        for c in self.claims:
            e = c['event']
            if c['active'] and not c['paid'] and self.day >= pd.Timestamp(e['pay_date']):
                c['paid'] = True
                if e.get('pure_premium_transfer'):
                    continue
                self.cash += c['net_cash']
                info = dict(event_id=e['event_id'], scheduled_date=e['pay_date'], credit_timing='conservative_session_close')
                if regime_for(e['record_date']) == 'legacy':
                    info.update(gross=str(c['gross']), upfront_withholding=str(c['upfront_tax']), withholding_is_scenario_not_account_receipt=True)
                self._record('cash_dividend', c['net_cash'], **info)
        self.closed = True

    def tax_reserve(self):
        total = ZERO
        for c in self.claims:
            if not c['active']:
                continue
            pending = (self.supplement(c, self.tax_lots[c['lot_id']]['acquired'], self.day, c['remaining_qty'])
                if c['event'].get('literal_mixed_coefficients') else
                dividend_supplement(c['event'], c['remaining_qty'], self.pending_rate(c)))
            total += pending+c['locked_tax']-c['tax_paid']
        return total
