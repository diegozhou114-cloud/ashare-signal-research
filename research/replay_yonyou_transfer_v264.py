"""Replay the verified legacy cash and premium transfer with the archived rankings."""
from decimal import Decimal
import sys
from unittest.mock import patch

import pandas as pd

import replay_additional_modern_cash as cash
import replay_adopted_cash_after_v248 as adopted
import replay_china_medicine_bonus_v246 as stock
import replay_stock_dividend_exit_v247 as exit_clock
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import read, sha


BASE_LEDGER = stock.StockDividendLedger
BASE_REPLAY = exit_clock.StockDividendExitReplay


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    proof = read(spec['new_cash_source'])
    assert proof['status'] == 'PASS_YONYOU_CASH_AND_STOCK_PREMIUM_TRANSFER'
    event, = proof['accepted_events']
    symbol = event['symbol']
    listing = pd.Timestamp(event['first_trading_date'])
    record, ex_date = (pd.Timestamp(event[key]) for key in ('record_date', 'ex_date'))
    assert record < ex_date < listing

    class YonyouLedger(BASE_LEDGER):
        def __init__(self, capital, sessions, cash_events, mixed_events=()):
            matched = [item for item in mixed_events if item['event_id'] == event['event_id']]
            assert not matched or matched == [event]
            super().__init__(capital, sessions, cash_events,
                             [item for item in mixed_events if item not in matched])
            if matched:
                assert not any((existing['symbol'], existing['ex_date']) == (symbol, event['ex_date'])
                               for existing in self.events)
                positions = [self.calendar.get_loc(day) for day in (record, ex_date, listing)]
                assert positions[0] + 1 == positions[1] == positions[2] - 1
                self.events.append(event)

    class YonyouReplay(BASE_REPLAY):
        def run(self):
            opening = exit_clock.physical.opening_guard

            def guard(frame, day, previous, side):
                reason = opening(frame, day, previous, side)
                if (not reason and side == 'sell' and day < listing and symbol in self.active
                        and frame is self.frames[symbol] and self.ledger.mixed_position(symbol)):
                    return 'WHOLE_POSITION_AWAITS_REGISTERED_TRANSFER_LISTING'
                return reason

            with patch.object(exit_clock.physical, 'opening_guard', guard):
                return super().run()

    def verify_claim(expected, detail, claim):
        assert expected == event == claim['event']
        journal = detail['simulated_journal']
        buy, = [row for row in journal if row.get('symbol') == symbol and row['kind'] == 'buy']
        quantity = buy['quantity']
        new_shares = Decimal('.2') * quantity
        assert new_shares == int(new_shares) and quantity == claim['original_qty'] > 0
        assert buy['date'] <= event['record_date']
        gross, net, tax = (coefficient * quantity for coefficient in map(Decimal, ('.30', '.285', '.045')))
        assert Decimal(claim['gross']) == gross and Decimal(claim['net_cash']) == net
        assert Decimal(claim['upfront_tax']) == gross - net
        known = {row['date'] for row in detail['equity'] if row['state'] == 'KNOWN_DIAGNOSTIC'}
        entries = [row for row in journal if row.get('event_id') == event['event_id']]
        credits = [row for row in entries if row['kind'] == 'MIXED_SHARE_CREDIT']
        payments = [row for row in entries if row['kind'] == 'cash_dividend']
        assert [(row['date'], row['quantity'], row['bonus_qty']) for row in credits] == (
            [(event['ex_date'], new_shares, 0)] if event['ex_date'] in known else [])
        assert claim['paid'] == (event['pay_date'] in known)
        assert [(row['date'], Decimal(row['cash_delta'])) for row in payments] == (
            [(event['pay_date'], net)] if claim['paid'] else [])
        sales = [row for row in journal if row.get('symbol') == symbol and row['kind'] == 'sell']
        if sales:
            sale, = sales
            assert sale['quantity'] == quantity + new_shares
            assert listing <= pd.Timestamp(sale['date']) <= pd.Timestamp(buy['date']) + pd.DateOffset(months=1)
        locked = tax if sales else Decimal(0)
        debit = -sum((Decimal(row['cash_delta']) for row in entries if row['kind'] == 'SIMULATED_TAX_DEBIT'), Decimal(0))
        assert Decimal(claim['locked_tax']) == locked and Decimal(claim['tax_paid']) == debit
        assert 0 <= debit <= locked and claim['remaining_qty'] == (0 if sales else quantity)
        return dict(event_id=event['event_id'], qty=quantity, credited_shares=int(new_shares) if credits else 0,
                    paid=claim['paid'], cash_cny=str(net), tax_paid_cny=str(debit),
                    executed_sale=sales[0]['date'] if sales else None)

    with (patch.object(stock, 'StockDividendLedger', YonyouLedger),
          patch.object(exit_clock, 'StockDividendExitReplay', YonyouReplay),
          patch.object(adopted.prior, 'verified_events', return_value=[event]),
          patch.object(adopted, 'verify_claim', verify_claim)):
        cash.process(action, protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
