"""Independently recheck every rolling case's selection and net accounting."""
from collections import Counter
from decimal import Decimal
import gzip
import json
import math
import sys
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_net_cohorts_v94 import BoundedFrames, COSTS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
import verify_cash_replay_v139 as accounting


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    public, data = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    receipt = read(public / 'summary.json')
    assert receipt['protocol_sha256'] == sha(protocol)
    for file, digest in receipt['output_sha256'].items():
        assert sha(file) == digest, file
    stored = read(public / 'case_results.json')
    scoring = read(spec['rolling_scores'])
    assert sha(scoring['scores']) == scoring['scores_sha256']
    scores = pd.read_parquet(ROOT / scoring['scores'])
    schedule = read(spec['v94_protocol'])
    clock = pd.read_csv(ROOT / schedule['calendar'], usecols=['date']).date
    cuts = list(clock[clock.between(schedule['start'], schedule['end'])].iloc[::5])
    assert len(cuts) == 670
    scores = scores[scores.date.dt.strftime('%Y-%m-%d').isin(cuts)]
    groups = {str(day.date()): frame for day, frame in scores.groupby('date')}
    orders = {(day, model): sorted(zip(frame[model], frame.symbol), key=lambda p: (-p[0], p[1]))[:20]
              for day, frame in groups.items() for model in MODELS}
    frames = BoundedFrames()
    previous_qty = accounting.qty_at

    def quantity(detail, symbol, day):
        pure_transfer = sum(row['quantity'] for row in detail['simulated_journal']
                            if row['kind'] == 'SIMULATED_PURE_TRANSFER_CREDIT'
                            and row['symbol'] == symbol and row['date'] <= day)
        return previous_qty(detail, symbol, day) + pure_transfer

    resolved, paths, checked = {}, 0, Counter()
    sequence = [(day, model, bps) for day in cuts for bps in COSTS for model in MODELS]
    with gzip.open(data / 'cases.jsonl.gz', 'rt') as stream, patch.object(accounting, 'qty_at', quantity):
        for index, (line, expected, identity) in enumerate(zip(stream, stored, sequence, strict=True), 1):
            entry = json.loads(line)
            case, ledger = entry['result'], entry['ledger']
            day, model, bps = identity
            assert case == expected and (case['signal_date'], case['model'], case['slippage_bps']) == identity
            if ledger is None:
                assert day == cuts[-1] and case['net_return'] is None
                checked['immature'] += 1
                continue
            expected_order = [symbol for _, symbol in orders[day, model]]
            observed_order = [(r['rank'], r['symbol']) for r in ledger['candidates'] if r['signal_date'] == day]
            assert [s for _, s in sorted(observed_order)] == expected_order
            paths += sum(row['state'] == 'KNOWN_DIAGNOSTIC' for row in ledger['equity'])
            accounting.check_snapshots(ledger, {symbol: frames[symbol] for symbol in expected_order})
            if case['net_return'] is None:
                assert case['reasons']
                checked['unresolved_mature'] += 1
                continue
            assert not case['end_physical_shares'] and not case['reasons']
            assert all(c['active'] and c['paid'] and not c['remaining_qty'] and
                       Decimal(c['locked_tax']) == Decimal(c['tax_paid']) for c in ledger['claims'])
            assert all(s['state'] == 'KNOWN_DIAGNOSTIC' for s in ledger['equity'])
            profit = Decimal(case['end_cash_cny']) - Decimal(200000)
            assert profit == sum(Decimal(b['net_pnl_cny']) for b in ledger['batches'])
            assert profit == Decimal(case['net_pnl_cny']) and (profit > 0) == case['sleeve_positive']
            exact = profit / Decimal(200000)
            assert float(exact) == case['net_return']
            resolved[day, model, bps] = exact
            checked['resolved'] += 1
            if index % 1000 == 0:
                print(f'Audited through case {index}', flush=True)
    assert checked == receipt['sample_counts']
    output = []
    for summary in receipt['overall']:
        bps = summary['slippage_bps']
        complete = [d for d in cuts if all((d, model, bps) in resolved for model in MODELS)]
        assert len(complete) == summary['common_resolved'] and summary['scheduled'] == len(cuts)
        for model in MODELS:
            entries = [resolved[d, model, bps] for d in complete]
            assert math.isclose(float(sum(entries) / len(entries)), summary['mean_net_return'][model], abs_tol=1e-15)
            assert sum(r > 0 for r in entries) / len(entries) == summary['positive_frequency'][model]
            assert sum((d, model, bps) in resolved for d in cuts) == summary['resolved_by_model'][model]
        output.append(dict(slippage_bps=bps, paired_identical_dates=len(complete)))
    report = public / 'verification.json'
    write(report, dict(status='PASS_FOUR_RANKINGS_AND_NET_ACCOUNTING', checked_at=utcnow(),
                       cases=len(stored), known_daily_accounts_checked=paths,
                       outcome_counts=dict(checked), matched_dates=output,
                       source_summary_sha256=sha(public / 'summary.json'), qualified_win_rate=None))
    print(report, dict(checked), output)


if __name__ == '__main__':
    verify(sys.argv[1])
