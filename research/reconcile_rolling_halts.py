"""Reclassify archived no-fill orders across the four models and holding periods."""
from collections import Counter
from decimal import Decimal
import gzip
import json
import sys

import pandas as pd

from asr_bulk_entry_v104a import batch_classify
from asr_eastmoney_pairs_v78 import utcnow
from asr_inherited_pauses_v96 import classify, pause_on
from asr_signal_audit_v87 import committed
from replay_rolling_ablation import comparison
from run_cash_conservation_v139 import ROOT, read, sha, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    source = read(spec['halt_audit'])
    assert source['status'] == 'PASS_ISSUER_HALT_WINDOWS_AND_ORIGINAL_ORDERS' and source['new_fills'] == 0
    facts = source['facts']
    covered = {fact['symbol'] for fact in facts}
    panels, outcomes = {}, {}
    for horizon, entry in spec['replays'].items():
        replay = read(entry)
        folder = ROOT / replay['report_directory']
        summary = read(folder / 'summary.json')
        audit = read(folder / 'verification.json')
        assert audit['cases'] == 8040 and audit['source_summary_sha256'] == sha(folder / 'summary.json')
        assert summary['hold_sessions'] == int(horizon)
        for file, digest in summary['output_sha256'].items():
            assert sha(file) == digest, file
        date_file = read(replay['v94_protocol'])['calendar']
        clock = pd.DatetimeIndex(pd.read_csv(ROOT / date_file, usecols=['date'], parse_dates=['date']).date)
        rows, changes = [], []
        ledger_path = ROOT / replay['data_directory'] / 'cases.jsonl.gz'
        with gzip.open(ledger_path, 'rt') as stream:
            for line, old in zip(stream, read(folder / 'case_results.json'), strict=True):
                item = json.loads(line)
                assert old == item['result']
                revised = old
                if old['net_return'] is None and any(g['symbol'] in covered for g in old.get('unknown_execution_inputs', [])):
                    detail = item['ledger']
                    entries = {}
                    for gap in old['unknown_execution_inputs']:
                        symbol, date = gap['symbol'], gap['date']
                        fact = pause_on(facts, symbol, date)
                        if fact:
                            entries[symbol, date] = dict(symbol=symbol, exact_opening_date=date, fact_id=fact['fact_id'])
                    revised, buys = batch_classify(dict(detail, result=old), list(entries.values()))
                    revised, sells = classify(dict(detail, result=revised), facts, clock)
                    if buys or sells:
                        if revised['net_return'] is not None:
                            pnl = Decimal(old['end_cash_cny']) - Decimal(200000)
                            assert pnl == Decimal(revised['net_pnl_cny'])
                            assert pnl == sum(Decimal(batch['net_pnl_cny']) for batch in detail['batches'])
                        changes.append(dict(signal_date=old['signal_date'], model=old['model'],
                                            slippage_bps=old['slippage_bps'], net_return=revised['net_return'],
                                            buys=buys, sells=sells))
                rows.append(revised)
        totals = Counter('immature' if row['state']=='IMMATURE_H5_AT_FROZEN_END'
                         else 'resolved' if row['net_return'] is not None else 'unresolved_mature' for row in rows)
        assert len(rows) == 8040
        outcomes[horizon] = dict(totals=totals, changes=changes, comparisons=comparison(rows),
                                 newly_settled=totals['resolved']-audit['outcome_counts']['resolved'])
        panel = pd.DataFrame(rows)
        panels[horizon] = panel[panel.slippage_bps.eq(10)].pivot(index='signal_date', columns='model', values='net_return')
    assert set(panels) == {'1', '3', '5'} and all(p.index.equals(panels['5'].index) for p in panels.values())
    shared = pd.concat(panels, axis=1).dropna()
    matched = {h:dict(mean_net_return=shared[h].mean().to_dict(), positive_frequency=shared[h].gt(0).mean().to_dict())
               for h in panels}
    bounds = {}
    for h, panel in panels.items():
        mature = panel.iloc[:-1]
        assert len(mature) == 669 and panel.iloc[-1].isna().all()
        candidate, original = mature['asr_no_upfrac_v85'], mature['asr']
        difference = int(candidate.gt(0).sum() - original.gt(0).sum())
        bounds[h] = [(difference - int(original.isna().sum())) / len(mature),
                     (difference + int(candidate.isna().sum())) / len(mature)]
    result = ROOT / spec['report']
    result.parent.mkdir(parents=True, exist_ok=True)
    write(result, dict(status='PASS_FOUR_MODEL_ARCHIVED_HALT_RECONCILIATION', checked_at=utcnow(),
         protocol_sha256=sha(protocol), holdings=outcomes, common_dates=shared.index.tolist(),
         common_10bp_metrics=matched, candidate_minus_asr_positive_frequency_bounds=bounds,
         qualified_win_rate=None))
    print(result, len(shared), {h:data['newly_settled'] for h, data in outcomes.items()})


if __name__ == '__main__':
    run(sys.argv[1])
