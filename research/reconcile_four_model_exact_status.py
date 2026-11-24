"""Update the four-model comparison using exact no-trade evidence."""
import gzip
import json
import sys
from collections import Counter
from decimal import Decimal

import pandas as pd

from asr_bulk_entry_v104a import batch_classify
from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_inherited_pauses_v96 import classify
from asr_signal_audit_v87 import committed
from replay_rolling_ablation import comparison
from run_cash_conservation_v139 import ROOT, read, sha, write


def reconcile(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    source = read(spec['exact_status_audit'])
    assert source['new_fills'] == 0 and len(source['facts']) == 7
    halt_facts = source['facts']
    buy_facts = [dict(symbol=f['symbol'], exact_opening_date=f['start_date'], fact_id=f['fact_id'])
                 for f in halt_facts]
    symbols = {f['symbol'] for f in halt_facts}
    results, outcomes, fingerprint = {}, {}, {}
    for horizon, replay in spec['replays'].items():
        folder = ROOT / read(replay)['report_directory']
        summary = read(folder / 'summary.json')
        audit = read(folder / 'verification.json')
        assert audit['source_summary_sha256'] == sha(folder / 'summary.json')
        assert audit['cases'] == 8040 and summary['hold_sessions'] == int(horizon)
        for file, digest in summary['output_sha256'].items():
            assert sha(file) == digest
        schedule = read(read(replay)['v94_protocol'])
        calendar = pd.DatetimeIndex(pd.read_csv(ROOT / schedule['calendar'],
                                               usecols=['date'], parse_dates=['date']).date)
        ledger = ROOT / read(replay)['data_directory'] / 'cases.jsonl.gz'
        previous = read(folder / 'case_results.json')
        changes, merged = [], []
        with gzip.open(ledger, 'rt') as archive:
            for line, old in zip(archive, previous, strict=True):
                item = json.loads(line)
                assert item['result'] == old
                updated = old
                if old.get('net_return') is None and any(
                    gap['symbol'] in symbols for gap in old.get('unknown_execution_inputs', [])
                ):
                    detail = item['ledger']
                    updated, buys = batch_classify(dict(detail, result=old), buy_facts)
                    updated, sells = classify(dict(detail, result=updated), halt_facts, calendar)
                    if buys or sells:
                        if updated['net_return'] is not None:
                            pnl = Decimal(old['end_cash_cny']) - Decimal(200000)
                            assert Decimal(updated['net_pnl_cny']) == pnl
                            assert sum(Decimal(b['net_pnl_cny']) for b in detail['batches']) == pnl
                        changes.append(dict(signal=old['signal_date'], model=old['model'],
                                            cost=old['slippage_bps'], return_before=old['net_return'],
                                            return_after=updated['net_return'], buy_proofs=buys, sell_proofs=sells))
                assert old.get('net_return') is None or updated == old
                merged.append(updated)
        totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END'
                         else 'resolved' if r['net_return'] is not None else 'unresolved_mature'
                         for r in merged)
        outcomes[horizon] = dict(totals=dict(totals), comparisons=comparison(merged), changes=changes,
                                 newly_settled=totals['resolved'] - audit['outcome_counts']['resolved'])
        frame = pd.DataFrame(merged)
        results[horizon] = (frame[frame.slippage_bps.eq(10)]
                            .pivot(index='signal_date', columns='model', values='net_return'))
        fingerprint[horizon] = sha(folder / 'verification.json')
    assert set(results) == {'1', '3', '5'} and all(r.index.equals(results['5'].index) for r in results.values())
    shared = pd.concat(results, axis=1).dropna()
    same_sample, frequency_bounds = {}, {}
    for horizon, result in results.items():
        frame = shared[horizon]
        assert set(frame.columns) == set(MODELS)
        same_sample[horizon] = dict(mean_net_return=frame.mean().to_dict(), positive_frequency=frame.gt(0).mean().to_dict())
        mature = result.iloc[:-1]
        assert len(mature) == 669 and result.iloc[-1].isna().all()
        winner, baseline = mature['asr_no_upfrac_v85'], mature['asr']
        positive_difference = int(winner.gt(0).sum() - baseline.gt(0).sum())
        frequency_bounds[horizon] = [(positive_difference - int(baseline.isna().sum())) / len(mature),
                                      (positive_difference + int(winner.isna().sum())) / len(mature)]
    target = ROOT / spec['report']
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(status='PASS_EXACT_STATUS_RECONCILIATION_ACROSS_HOLDING_PERIODS', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), exact_status_sha256=sha(spec['exact_status_audit']),
                       previous_accounting_sha256=fingerprint, horizons=outcomes, same_sample=same_sample,
                       candidate_minus_asr_positive_frequency_bounds=frequency_bounds,
                       jointly_settled_dates=shared.index.tolist(), slippage_bps=10, qualified_win_rate=None))
    print('Jointly settled dates', len(shared), 'newly settled', {h: r['newly_settled'] for h, r in outcomes.items()})


if __name__ == '__main__':
    reconcile(sys.argv[1])
