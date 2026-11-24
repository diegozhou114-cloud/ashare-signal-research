"""Apply the audited legacy transfer and record date to each frozen model."""
import sys
from unittest.mock import patch

import replay_rolling_ablation_latest as enriched
import replay_rolling_horizons as early_exit
import replay_yangnong_record_date_v265 as corrected
import replay_yonyou_transfer_v264 as transfer
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import read, sha


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for source, digest in spec['frozen_sha256'].items():
        assert sha(source) == digest, source
    confirmed = read(spec['three_model_record_date_audit'])
    assert len(confirmed['cases']) == 6 and all(item['record_close_shares'] == 0 for item in confirmed['cases'])
    old_verified = enriched.verified_events

    def verified_events(file):
        if file == spec['legacy_transfer_source']:
            proof = read(file)
            assert proof['status'] == 'PASS_YONYOU_CASH_AND_STOCK_PREMIUM_TRANSFER'
            return proof['accepted_events']
        return old_verified(file)

    def compare_models(action, _):
        assert action == 'replay'
        replay_class = transfer.exit_clock.StockDividendExitReplay
        replay = enriched.run if spec['hold_sessions'] == 5 else early_exit.run
        with (patch.object(enriched, 'StockDividendExitReplay', replay_class),
              patch.object(enriched, 'verified_events', verified_events)):
            replay(protocol)

    with patch.object(transfer.cash, 'process', compare_models):
        corrected.run('replay', spec['three_model_record_date_protocol'])


if __name__ == '__main__':
    run(sys.argv[1])
