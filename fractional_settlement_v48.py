"""Conditional integer-allocation scenarios; never a historical allocation claim."""
from copy import deepcopy
from decimal import ROUND_CEILING, ROUND_FLOOR
import re

import pandas as pd

from cash_settlement import number
from holding_tax_v20 import holding_tier
from physical_replay_v36 import SimulationLedger as CashSimulationLedger
from physical_replay_v45 import PhysicalReplay as FrozenReplay
from transfer_settlement_v45 import TransferSimulationLedger

TARGET = 'v46_sz002385_2013-05-28'
ASSUMPTION = 'UNVERIFIED_CONSERVATIVE_INTEGER_ALLOCATION'


class FractionalScenarioLedger(TransferSimulationLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=(), allocation_case=None):
        super().__init__(capital, sessions, cash_events, mixed_events)
        self.allocation_case = deepcopy(allocation_case)
        if allocation_case is None:
            return
        a = self.allocation_case
        targets = [e for e in self.events if e['event_id'] == TARGET]
        if len(targets) != 1 or a.get('event_id') != TARGET:
            raise ValueError('Scenario target must be the registered Dabeinong action')
        e = targets[0]
        if (e['symbol'] != 'sz002385' or e['record_date'] != '2013-05-27' or
                number(e['bonus_per_share']) != 0 or number(e['transfer_per_share']) != number('0.9989711')):
            raise ValueError('Scenario may not replace literal issuer coefficients')
        if any(a.get(k) != e[k] for k in ['primary_sha256','source_review_sha256']):
            raise ValueError('Scenario source fingerprint mismatch')
        if (not re.fullmatch('[0-9a-f]{64}',a.get('protocol_sha256','')) or
                a.get('assumption_kind') != ASSUMPTION or a.get('actual_allocation_verified') is not False):
            raise ValueError('Missing explicit unverified scenario provenance')
        q, allocated = a.get('original_qty'), a.get('transfer_qty')
        if type(q) is not int or q <= 0 or type(allocated) is not int:
            raise ValueError('Scenario quantities must be positive-original and integer-allocation')
        theoretical = number(e['transfer_per_share'])*q
        choices = {int(theoretical.to_integral_value(rounding=m)) for m in [ROUND_FLOOR,ROUND_CEILING]}
        if allocated not in choices:
            raise ValueError('Allocation outside the conservative integer alternatives')

    def share_quantities(self, event, original_qty):
        bonus = number(event['bonus_per_share'])*original_qty
        transfer = number(event['transfer_per_share'])*original_qty
        if self.allocation_case is not None and event['event_id'] == TARGET:
            if original_qty != self.allocation_case['original_qty']:
                raise ValueError('SCENARIO_ORIGINAL_QUANTITY_MISMATCH')
            transfer = number(self.allocation_case['transfer_qty'])
        if bonus != int(bonus) or transfer != int(transfer):
            raise ValueError('MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
        return int(bonus), int(transfer)

    def scope_guard(self, day, clock):
        if self.allocation_case is None or clock == 'PRE_OPEN':
            return super().scope_guard(day,clock)
        # Same record-close guards and order as v37, except the one registered
        # allocation assumption replaces its fractional-quantity refusal.
        day = pd.Timestamp(day)
        closing = self.quantities(self.physical_lots)
        for e in self.events:
            symbol = e['symbol']
            if pd.Timestamp(e['record_date']) != day or not closing.get(symbol,0):
                continue
            lots = [l for l in self.tax_lots if l['symbol'] == symbol and l['quantity']]
            if any(l.get('tax_age_unknown',False) for l in lots):
                return dict(reason='NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD',symbol=symbol)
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
                return dict(reason='MIXED_SINGLE_LOT_SCOPE_EXCEEDED',symbol=symbol)
            try:
                self.share_quantities(e,closing[symbol])
            except ValueError as exc:
                return dict(reason=str(exc),symbol=symbol)
            if holding_tier(lots[0]['acquired'] if lots else day,day) != 'SHORT':
                return dict(reason='MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN',symbol=symbol)
        return None

    def on_open(self, day):
        if self.allocation_case is None:
            return super().on_open(day)
        # Validate all pending quantities before changing session, cash or lots.
        scheduled = []
        for c in self.claims:
            e = c['event']
            if e.get('literal_mixed_coefficients') and pd.Timestamp(e['credit_date']) == pd.Timestamp(day):
                bonus,transfer = self.share_quantities(e,c['original_qty'])
                scheduled.append((c,bonus,transfer))
        CashSimulationLedger.on_open(self,day)
        self.new_credits,self.mixed_sold_today = [],set()
        for c,bonus,transfer in scheduled:
            e,q = c['event'],bonus+transfer
            self.physical_lots.append(dict(symbol=e['symbol'],acquired=self.day,quantity=q,
                corporate_action_credit=True,first_trading_date=e['first_trading_date'],event_id=e['event_id']))
            self.tax_lots.append(dict(id=len(self.tax_lots),symbol=e['symbol'],acquired=None,
                quantity=q,tax_age_unknown=True,event_id=e['event_id']))
            self.open_quantities[e['symbol']] = self.open_quantities.get(e['symbol'],0)+q
            row = dict(symbol=e['symbol'],event_id=e['event_id'],original_qty=c['original_qty'],
                bonus_qty=bonus,transfer_qty=transfer,quantity=q,economic_batch_id=c.get('economic_batch_id'),
                new_share_tax_age_verified=False)
            if e['event_id'] == TARGET:
                row.update(allocation_assumption=deepcopy(self.allocation_case),
                    literal_transfer_per_share=e['transfer_per_share'],
                    theoretical_transfer_qty=str(number(e['transfer_per_share'])*c['original_qty']),
                    actual_allocation_verified=False)
            self.new_credits.append(row)
            self._record('MIXED_SHARE_CREDIT',**row)


class ScenarioReplay(FrozenReplay):
    def __init__(self, sessions, scores, strategy, slippage_bps, frames, catalog, cash_events,
                 factor_observations=(), mixed_events=(), allocation_case=None):
        super().__init__(sessions,scores,strategy,slippage_bps,frames,catalog,cash_events,
                         factor_observations,mixed_events=mixed_events)
        events = list(self.events.values())
        self.ledger = FractionalScenarioLedger('200000',self.sessions,
            [e for e in events if not e.get('literal_mixed_coefficients')],
            [e for e in events if e.get('literal_mixed_coefficients')],allocation_case=allocation_case)
