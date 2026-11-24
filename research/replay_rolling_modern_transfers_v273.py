"""Apply two audited modern premium-share actions to the four-model replay."""
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import replay_rolling_ablation_latest as enriched
import replay_rolling_cash_batch_v271 as previous
from asr_signal_audit_v87 import committed
from replay_modern_transfers_v272 import check_claim
from replay_stock_dividend_exit_v247 import huatai, physical
from run_cash_conservation_v139 import read, sha


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    file = spec['new_cash_proof']
    proof = read(file)
    assert sha(file) == spec['frozen_sha256'][file]
    assert proof['status'] == 'PASS_ADOPTED_MODERN_CASH_AND_PREMIUM_TRANSFER'
    transfers = proof['accepted_events']
    original_verify = previous.verified_events

    def verified(source):
        return transfers if source == file else original_verify(source)

    engine = enriched.rolling.engine
    original_execute = engine.execute

    def execute(*args):
        ledger_type, replay_type = huatai.HuataiTransferLedger, sleeve.PhysicalReplay
        available = {event['symbol']:pd.Timestamp(event['first_trading_date']) for event in transfers}

        class Ledger(ledger_type):
            def __init__(self, capital, sessions, cash_events, mixed_events=()):
                own = [e for e in mixed_events if e in transfers]
                super().__init__(capital, sessions, cash_events, [e for e in mixed_events if e not in own])
                for event in own:
                    assert not any((e['symbol'], e['ex_date']) == (event['symbol'], event['ex_date'])
                                   for e in self.events)
                    self.events.append(event)

        class Replay(replay_type):
            def run(self):
                opening = physical.opening_guard

                def guard(frame, date, prior, side):
                    reason = opening(frame, date, prior, side)
                    if not reason and side == 'sell':
                        for symbol, first_sale in available.items():
                            if (symbol in self.active and date < first_sale and frame is self.frames[symbol]
                                    and self.ledger.mixed_position(symbol)):
                                return 'WHOLE_POSITION_AWAITS_TRANSFER_AVAILABILITY'
                    return reason

                with patch.object(physical, 'opening_guard', guard):
                    return super().run()

        with (patch.object(huatai, 'HuataiTransferLedger', Ledger),
              patch.object(sleeve, 'PhysicalReplay', Replay)):
            return original_execute(*args)

    with (patch.object(previous, 'verified_events', verified),
          patch.object(previous, 'verify_claim', check_claim),
          patch.object(enriched, 'verified_events', verified),
          patch.object(engine, 'execute', execute)):
        previous.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
