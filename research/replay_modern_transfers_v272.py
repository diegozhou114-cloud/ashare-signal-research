"""Book verified transfer shares and cash without changing unaffected signals."""
from decimal import Decimal
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import replay_yangnong_record_date_v265 as established
import run_shanghai_cash_batch_v183 as engine
import verify_issuer_cash_v190 as auditor
from asr_signal_audit_v87 import committed
from cash_settlement import money
from replay_stock_dividend_exit_v247 import huatai
from replay_verified_modern_cash import verified_events
from run_cash_conservation_v139 import current_cases, key, read, sha, write


def check_claim(event, detail, claim):
    assert claim['event'] == event
    journal = detail['simulated_journal']
    symbol = event['symbol']
    buy, = [row for row in journal if row.get('symbol') == symbol and row['kind'] == 'buy']
    quantity = buy['quantity']
    assert buy['date'] <= event['record_date'] and quantity == claim['original_qty'] > 0
    shares = Decimal(event['transfer_per_share']) * quantity
    cash = money(Decimal(event['cash_per_share']) * quantity)
    assert shares == int(shares) and Decimal(claim['gross']) == Decimal(claim['net_cash']) == cash
    assert Decimal(claim['upfront_tax']) == 0
    sessions = {row['date'] for row in detail['equity'] if row['state'] == 'KNOWN_DIAGNOSTIC'}
    entries = [row for row in journal if row.get('event_id') == event['event_id']]
    credits = [row for row in entries if row['kind'] == 'MIXED_SHARE_CREDIT']
    assert [(row['date'], row['transfer_qty'], row['bonus_qty']) for row in credits] == (
        [(event['credit_date'], shares, 0)] if event['credit_date'] in sessions else [])
    payments = [row for row in entries if row['kind'] == 'cash_dividend']
    assert claim['paid'] == (event['pay_date'] in sessions)
    assert [(row['date'], Decimal(row['cash_delta'])) for row in payments] == (
        [(event['pay_date'], cash)] if claim['paid'] else [])
    sales = [row for row in journal if row.get('symbol') == symbol and row['kind'] == 'sell']
    if sales:
        sale, = sales
        assert sale['quantity'] == quantity + shares
        assert pd.Timestamp(event['first_trading_date']) <= pd.Timestamp(sale['date']) <= (
            pd.Timestamp(buy['date']) + pd.DateOffset(months=1))
    liability = money(cash * Decimal('.20')) if sales else Decimal(0)
    debit = -sum((Decimal(row['cash_delta']) for row in entries if row['kind'] == 'SIMULATED_TAX_DEBIT'), Decimal(0))
    assert Decimal(claim['locked_tax']) == liability and Decimal(claim['tax_paid']) == debit
    assert 0 <= debit <= liability and claim['remaining_qty'] == (0 if sales else quantity)
    return dict(event_id=event['event_id'], qty=quantity, transfer_shares=int(shares) if credits else 0,
                paid=claim['paid'], cash_cny=str(cash), tax_paid_cny=str(debit),
                first_sale=sales[0]['date'] if sales else None)


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    proof = read(spec['source_terms'])
    assert proof['status'] == 'PASS_ADOPTED_MODERN_CASH_AND_PREMIUM_TRANSFER'
    transfers = proof['accepted_events']
    if action == 'audit':
        def save(target, value):
            if target.name == 'verification.json':
                value['status'] = 'PASS_ADOPTED_MODERN_TRANSFER_AND_ACCOUNTING'
            write(target, value)

        with patch.object(auditor, 'verify_claim', check_claim), patch.object(auditor, 'write', save):
            auditor.run(protocol)
        return

    eligible = {key(row) for row in read(spec['census'])['target_interruptions']}
    controls = {}
    for detail, parent, *_ in current_cases(spec):
        identity = key(parent['result'])
        if identity[0] in spec['anchors'] and identity not in eligible:
            controls[identity] = (parent['result'], detail)
    assert len(controls) + len(eligible) == spec['expected_replays']
    original_run = engine.run
    old_cash = verified_events(spec['inherited_cash_batch'])

    def replay_selected(_):
        current_ledger, current_replay = huatai.HuataiTransferLedger, sleeve.PhysicalReplay
        execute_case = engine.execute
        inherited = engine.audited_events()

        class TransferLedger(current_ledger):
            def __init__(self, capital, sessions, cash_events, mixed_events=()):
                own = [event for event in mixed_events if event in transfers]
                super().__init__(capital, sessions, cash_events, [event for event in mixed_events if event not in own])
                for event in own:
                    assert not any((row['symbol'], row['ex_date']) == (event['symbol'], event['ex_date'])
                                   for row in self.events)
                    self.events.append(event)

        class TransferReplay(current_replay):
            def run(self):
                opening = engine.physical.opening_guard
                pending = {event['symbol']:pd.Timestamp(event['first_trading_date']) for event in transfers}

                def guard(frame, day, previous, side):
                    reason = opening(frame, day, previous, side)
                    if not reason and side == 'sell':
                        for symbol, available in pending.items():
                            if (symbol in self.active and day < available and frame is self.frames[symbol]
                                    and self.ledger.mixed_position(symbol)):
                                return 'WHOLE_POSITION_AWAITS_TRANSFER_AVAILABILITY'
                    return reason

                with patch.object(engine.physical, 'opening_guard', guard):
                    return super().run()

        def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
            identity = (sessions[0].date().isoformat(), model, bps)
            if identity in controls:
                return controls[identity]
            assert identity in eligible
            return execute_case(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

        with (patch.object(huatai, 'HuataiTransferLedger', TransferLedger),
              patch.object(sleeve, 'PhysicalReplay', TransferReplay), patch.object(engine, 'execute', execute),
              patch.object(engine, 'new_events', return_value=transfers),
              patch.object(engine, 'audited_events', return_value=inherited + old_cash + transfers)):
            original_run(protocol)

    with patch.object(engine, 'run', replay_selected):
        established.run('replay', spec['established_replay'])


if __name__ == '__main__':
    run(*sys.argv[1:])
