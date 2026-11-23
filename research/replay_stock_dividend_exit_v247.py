"""Retain the whole-position order until the simulated credit is sellable."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import replay_china_medicine_bonus_v246 as prior
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import read

physical = prior.prior.replay.physical
huatai = prior.prior.huatai
CHINA_MEHECO = 'sh600056'
DEFERRED = 'WHOLE_POSITION_AWAITS_SIMULATED_BONUS_AVAILABILITY'
EVENT = 'v246_sh600056_2022-06-24'


class StockDividendExitReplay(huatai.HuataiReplay):
    def run(self):
        guard = physical.opening_guard

        def defer(frame, day, previous, side):
            reason = guard(frame, day, previous, side)
            if reason or side != 'sell' or CHINA_MEHECO not in self.active or day != pd.Timestamp('2022-06-27'):
                return reason
            if frame is not self.frames[CHINA_MEHECO]:
                return reason
            unavailable = any(lot.get('event_id') == EVENT and lot['quantity'] > 0
                              and not self.ledger.sellable(lot, day) for lot in self.ledger.physical_lots)
            return DEFERRED if unavailable else reason

        with patch.object(physical, 'opening_guard', defer):
            return super().run()


def verify_claim(event, detail, claim):
    result = prior.verify_claim(event, detail, claim)
    listing_orders = [order for order in detail['orders'] if order['symbol'] == CHINA_MEHECO
                      and order['side'] == 'sell' and order['date'] == event['issuer_listing_date']]
    deferred, = listing_orders
    assert deferred['status'] == 'BLOCKED' and deferred['filled_qty'] == 0 and deferred['reason'] == DEFERRED
    assert all(deferred.get(field) is None for field in ('price', 'notional', 'fees', 'cash_after'))
    sales = [order for order in detail['orders'] if order['symbol'] == CHINA_MEHECO
             and order['side'] == 'sell' and order['filled_qty']]
    return dict(result, first_simulated_sale=sales[0]['date'] if sales else None,
                deferred_on=deferred['date'])


if __name__ == '__main__':
    action, protocol = sys.argv[1:]
    assert read(protocol)['listing_exit_policy'] == 'V246_WHOLE_POSITION_WAIT_THROUGH_LISTING_OPEN'
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(huatai, 'HuataiReplay', StockDividendExitReplay),
          patch.object(prior.audit, 'verify_claim', verify_claim)):
        {'replay': prior.replay, 'audit': prior.audit.run}[action](protocol)
