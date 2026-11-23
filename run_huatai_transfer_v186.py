"""Replay Huatai's verified pure transfer in the original H5 account scenarios."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

from cash_settlement import number
import deferred_sleeve_v139 as sleeve
from run_cash_conservation_v139 import read, sha
import run_shanghai_cash_batch_v183 as previous

SOURCE = 'reports_v3/asr_v184/huatai_originals_20261120/source_verification.json'
SOURCE_SHA = '96f5f480a071d0729d994a33ef1df0fa5f44e7013c0cb2a8d0404d25be962473'
EVENT_ID = 'v186_sh600308_2023-05-29'
prior_cash_events = previous.new_events


def verified_event():
    if sha(SOURCE) != SOURCE_SHA:
        raise ValueError('Changed Huatai source review')
    source = read(SOURCE)
    if source['status'] != 'PASS_HUATAI_ISSUER_TERMS_AND_FROZEN_POSITION_EXPOSURE':
        raise ValueError('Unqualified Huatai issuer terms')
    names = ('symbol', 'record_date', 'ex_date', 'first_listing_date', 'transfer_per_share')
    # The physical executor dispatches all share-changing events through its
    # mixed_events input. The ledger keeps this event outside cash claims.
    return dict({name: source[name] for name in names}, event_id=EVENT_ID,
                literal_mixed_coefficients=True, source_review_sha256=SOURCE_SHA)


class HuataiTransferLedger(previous.ShanghaiCashLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        mixed_events = list(mixed_events)
        matched = [event for event in mixed_events if event['event_id'] == EVENT_ID]
        if len(matched) > 1 or (matched and matched[0] != verified_event()):
            raise ValueError('Duplicate or changed pure transfer')
        old = [event for event in mixed_events if event['event_id'] != EVENT_ID]
        with patch.object(previous, 'new_events', prior_cash_events):
            super().__init__(capital, sessions, cash_events, old)
        self.transfer = matched[0] if matched else None
        self.registered_quantity = 0
        if self.transfer:
            record = pd.Timestamp(self.transfer['record_date'])
            listing = pd.Timestamp(self.transfer['first_listing_date'])
            if record not in self.calendar or listing not in self.calendar:
                raise ValueError('Missing pure transfer calendar')
            if self.calendar.get_loc(listing) != self.calendar.get_loc(record) + 1:
                raise ValueError('Unexpected pure transfer interval')
            if listing == self.calendar[-1]:
                raise ValueError('Missing post-listing session for conservative sale availability')
            self.transfer_sale_start = self.calendar[self.calendar.get_loc(listing) + 1]

    def scope_guard(self, day, clock):
        prior = super().scope_guard(day, clock)
        event = self.transfer
        if prior or not event or clock != 'RECORD_CLOSE' or day != pd.Timestamp(event['record_date']):
            return prior
        symbol = event['symbol']
        lots = [lot for lot in self.physical_lots if lot['symbol'] == symbol and lot['quantity']]
        if not lots:
            return None
        quantity = sum(lot['quantity'] for lot in lots) * number(event['transfer_per_share'])
        if len(lots) != 1 or quantity != int(quantity):
            return dict(symbol=symbol, reason='PURE_TRANSFER_REQUIRES_ONE_LOT_AND_EXACT_WHOLE_SHARES')
        return None

    def on_close(self):
        super().on_close()
        if self.transfer and self.day == pd.Timestamp(self.transfer['record_date']):
            self.registered_quantity = self.quantities(self.physical_lots).get(self.transfer['symbol'], 0)

    def on_open(self, day):
        super().on_open(day)
        event = self.transfer
        if not event or not self.registered_quantity or self.day != pd.Timestamp(event['first_listing_date']):
            return
        symbol = event['symbol']
        amount = self.registered_quantity * number(event['transfer_per_share'])
        if amount != int(amount) or self.open_quantities.get(symbol) != self.registered_quantity:
            raise ValueError('Cannot reconcile whole-share transfer to registered holding')
        quantity = int(amount)
        receipt = dict(symbol=symbol, event_id=EVENT_ID, original_qty=self.registered_quantity,
                       quantity=quantity, economic_batch_id=self.active_batch_id(symbol),
                       actual_broker_credit_time=None, listing_date=event['first_listing_date'],
                       earliest_simulated_sale_date=str(self.transfer_sale_start.date()))
        # Recognize the share interest for ex-date valuation. Sales of the
        # credited lot start on the next session in this simulation.
        self.physical_lots.append(dict(symbol=symbol, acquired=self.day, quantity=quantity,
            corporate_action_credit=True, first_trading_date=str(self.transfer_sale_start.date()), event_id=EVENT_ID))
        self.tax_lots.append(dict(id=len(self.tax_lots), symbol=symbol, acquired=None,
                                     quantity=quantity, tax_age_unknown=True, event_id=EVENT_ID))
        self.open_quantities[symbol] += quantity
        self.new_credits.append(receipt)
        self._record('SIMULATED_PURE_TRANSFER_CREDIT', **receipt)

    def mixed_position(self, symbol):
        transferred = any(lot.get('event_id') == EVENT_ID and lot['symbol'] == symbol and lot['quantity']
                          for lot in self.physical_lots)
        return bool(transferred) or super().mixed_position(symbol)


class HuataiReplay(previous.physical.PhysicalReplay):
    def __init__(self, *args, **kwargs):
        with patch.object(previous.physical, 'SimulationLedger', HuataiTransferLedger):
            super().__init__(*args, **kwargs)
        self.ledger.active_batch_id = self.batch_id_for

    def batch_id_for(self, symbol):
        return self.active[symbol]['batch_id']


def run(protocol):
    prior_events = previous.audited_events()
    event = verified_event()
    base_classify = previous.classify

    def classify(*args):
        result, proofs = base_classify(*args)
        if result['net_return'] is not None:
            result['state'] = 'RESOLVED_V186_PURE_TRANSFER'
        return result, proofs

    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must be offline')

    with (patch.object(previous, 'new_events', return_value=[event]),
          patch.object(previous, 'audited_events', return_value=[*prior_events, event]),
          patch.object(previous, 'classify', side_effect=classify),
          patch.object(sleeve, 'PhysicalReplay', HuataiReplay),
          patch.object(socket.socket, 'connect', offline),
          patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline)):
        previous.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
