"""Perturb future frame values while reproducing every account's earlier prefix."""
import ast
from io import StringIO
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_inputs_v35 import write_new
OUT = ROOT/'data_research/asr_v36'
PUB = ROOT/'reports_v3/asr_v36'
from asr_reference_ingest import sha
from asr_replay_v8 import calendar
from physical_replay_v36 import PhysicalReplay
from run_asr_physical_v35 import FrozenFrames


def csv_normalize(frame):
    result = pd.read_csv(StringIO(frame.to_csv(index=False)), dtype=str).fillna('')
    for field in ('physical_shares', 'tax_shares'):
        if field in result:
            result[field] = result[field].map(lambda x: json.dumps(ast.literal_eval(x), sort_keys=True) if x else x)
    if 'overdue_batches' in result:
        result['overdue_batches'] = pd.to_numeric(result.overdue_batches).astype(int).astype(str)
    return result


def run():
    cutoff = pd.Timestamp('2013-02-28')
    sessions = calendar()
    prefix = sessions[sessions <= cutoff]
    original = FrozenFrames()

    class AlteredFuture:
        def __init__(self):
            self.cache = {}

        def __getitem__(self, symbol):
            if symbol not in self.cache:
                f = original[symbol].copy()
                mask = f.index > cutoff
                for field in ('raw_open', 'raw_close', 'open', 'close', 'amount'):
                    f[field] = f[field].astype(float)
                    f.loc[mask, field] *= 1.731
                for field in ('is_st', 'is_suspended', 'source_row_valid'):
                    f.loc[mask, field] = ~f.loc[mask, field].eq(True)
                self.cache[symbol] = f
            return self.cache[symbol]

    summary = json.loads((PUB/'summary.json').read_text())
    scores = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    # Keep full future rows present; change their ranking without changing past.
    future = scores.date.gt(cutoff)
    for name in summary['strategies']:
        scores.loc[future, name] = -scores.loc[future, name]*3
    catalog = pd.read_csv(PUB/'event_readiness.csv')
    cash = json.loads((ROOT/'data_research/asr_v35/cash_events.json').read_text())
    factors = pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    frames = AlteredFuture()
    rows = []
    for account in summary['accounts']:
        name = account['account']
        replay = PhysicalReplay(prefix, scores, account['strategy'], account['slippage_bps'], frames, catalog, cash, factors)
        _, equity, orders, _, candidates = replay.run()
        expected_equity = pd.read_csv(OUT/f'{name}__equity.csv', dtype=str).fillna('')
        expected_equity = expected_equity[expected_equity.date.le(str(cutoff.date()))].reset_index(drop=True)
        # Full-history CSV has columns introduced only by later unresolved rows;
        # this fixture prefix has no interruption. Compare the common schema.
        actual_equity = csv_normalize(equity)
        expected_equity = csv_normalize(expected_equity)[actual_equity.columns]
        pd.testing.assert_frame_equal(actual_equity, expected_equity)
        expected_orders = pd.read_csv(OUT/f'{name}__orders.csv', dtype=str).fillna('')
        expected_orders = expected_orders[expected_orders.date.le(str(cutoff.date()))].reset_index(drop=True)
        pd.testing.assert_frame_equal(csv_normalize(orders), expected_orders)
        expected_candidates = pd.read_csv(OUT/f'{name}__candidates.csv', dtype=str).fillna('')
        expected_candidates = expected_candidates[expected_candidates.entry_date.le(str(cutoff.date())) & expected_candidates.entry_date.ne('')].reset_index(drop=True)
        actual_candidates = csv_normalize(candidates)
        actual_candidates = actual_candidates[actual_candidates.entry_date.ne('')].reset_index(drop=True)
        pd.testing.assert_frame_equal(actual_candidates, expected_candidates)
        rows.append(dict(account=name, prefix_sessions=len(prefix), past_order_rows=len(orders),
                         past_candidates=len(expected_candidates), status='PASS'))
    write_new(PUB/'execution_causality.json', dict(status='PASS', cutoff=str(cutoff.date()), accounts=rows,
        perturbations=['All later cached open/close/raw prices and amount', 'Later ST/suspension/source-valid statuses',
                       'All later supplied strategy scores'], full_future_source_rows_retained=True,
        original_full66_causality_audit_sha256=sha(ROOT/'reports_v3/asr_v11/causality_audit.json'),
        original_scoring_reproduced=True, scope='All12 executor prefixes, not a new training or new full66 perturbation run',
        qualified_win_rate=None))
    print('PASS: all12 execution prefixes unchanged under future perturbation')


if __name__ == '__main__':
    run()
