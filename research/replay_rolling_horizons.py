"""Compare early exits using the same sealed ranking and physical replay ledger."""
import sys
from unittest.mock import patch

import pandas as pd

import replay_rolling_ablation_latest as enriched
from replay_stock_dividend_exit_v247 import StockDividendExitReplay
from run_cash_conservation_v139 import read, sha, write


def run(protocol):
    spec = read(protocol)
    horizon = spec['hold_sessions']
    if horizon not in (1, 3):
        raise ValueError('Expected a one- or three-session holding period')
    parent = read(spec['comparison_protocol'])
    for key in ('rolling_scores', 'v94_protocol', 'inherited_cash_sources', 'additional_opening_audits'):
        if spec[key] != parent[key]:
            raise ValueError('Changed historical comparison input: ' + key)

    class ShorterExitReplay(StockDividendExitReplay):
        def instruction(self, day, symbol, side, quantity, reason='', **extra):
            if side == 'buy' and quantity:
                batch = self.active[symbol]
                assert batch['batch_id'] == extra['batch_id']
                batch['due_index'] = self.sessions.get_loc(day) + horizon
            super().instruction(day, symbol, side, quantity, reason, **extra)

        def action_guard(self, day, clock):
            # The inherited runner still checkpoints through H5. Once the earlier
            # exit is settled, keep its cash state through that same checkpoint.
            due_time = day >= self.sessions[horizon + 1]
            outstanding = any(not c['paid'] or c['remaining_qty'] or c['locked_tax'] != c['tax_paid']
                              for c in self.ledger.claims)
            if due_time and not self.active and not outstanding:
                return
            super().action_guard(day, clock)

        def run(self):
            result = super().run()
            batches = result[3]
            if not batches.empty:
                entry = self.sessions.get_indexer(pd.to_datetime(batches.entry_date))
                assert (entry >= 0).all() and (entry + horizon == batches.due_index).all()
                closed = batches.exit_date.notna()
                actual = self.sessions.get_indexer(pd.to_datetime(batches.loc[closed, 'exit_date']))
                assert (actual >= batches.loc[closed, 'due_index']).all()
            return result

    def save(target, value):
        if target.name == 'summary.json':
            value.update(hold_sessions=horizon, scheduled_cohorts_shared_with_h5=True,
                         comparison_protocol_sha256=sha(spec['comparison_protocol']))
        write(target, value)

    with (patch.object(enriched, 'StockDividendExitReplay', ShorterExitReplay),
          patch.object(enriched.rolling, 'write', save)):
        enriched.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
