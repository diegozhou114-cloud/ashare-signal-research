"""Pass the checked transfer to both the exposure census and physical ledger."""
import sys
from unittest.mock import patch

import replay_yonyou_transfer_v264 as replay
from run_cash_conservation_v139 import read


def run(action, protocol):
    spec = read(protocol)
    source = spec['new_cash_source']
    assert source in spec['inherited_cash_sources']
    load_cash = replay.cash.verified_events

    def verified_events(path):
        if path == source:
            proof = read(path)
            assert proof['status'] == 'PASS_YONYOU_CASH_AND_STOCK_PREMIUM_TRANSFER'
            return proof['accepted_events']
        return load_cash(path)

    with patch.object(replay.cash, 'verified_events', verified_events):
        replay.run(action, protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
