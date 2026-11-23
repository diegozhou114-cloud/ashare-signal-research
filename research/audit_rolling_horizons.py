"""Check the shorter paper-replay clocks and compare identical settled dates."""
import argparse
import gzip
import json

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def check_clocks(protocol):
    committed(protocol)
    spec = read(protocol)
    horizon = spec['hold_sessions']
    public = ROOT / spec['report_directory']
    summary = read(public / 'summary.json')
    accounting = read(public / 'verification.json')
    assert summary['hold_sessions'] == horizon and summary['protocol_sha256'] == sha(protocol)
    assert accounting['source_summary_sha256'] == sha(public / 'summary.json')
    schedule = read(spec['v94_protocol'])
    calendar = pd.read_csv(ROOT / schedule['calendar'], usecols=['date']).date
    dates = calendar[calendar.between(schedule['start'], schedule['end'])].tolist()
    clock = {day: index for index, day in enumerate(dates)}
    cases = ROOT / spec['data_directory'] / 'cases.jsonl.gz'
    assert summary['output_sha256'][str(cases.relative_to(ROOT))] == sha(cases)
    batches, sales = 0, 0
    with gzip.open(cases, 'rt') as stream:
        for line in stream:
            row = json.loads(line)
            ledger = row['ledger']
            if ledger is None:
                continue
            anchor = clock[row['result']['signal_date']]
            expected_entry, due = anchor + 1, anchor + 1 + horizon
            for batch in ledger['batches']:
                assert clock[batch['entry_date']] == expected_entry and batch['due_index'] == horizon + 1
                assert batch['exit_date'] is None or clock[batch['exit_date']] >= due
                batches += 1
            for order in ledger['orders']:
                if order['side'] == 'sell':
                    assert clock[order['date']] >= due
                    sales += 1
    proof = dict(holding_sessions=horizon, batches_checked=batches, sell_attempts_checked=sales,
                 proof_sha256=sha(public / 'verification.json'), covered_cases=accounting['cases'])
    receipt = public / 'clock_verification.json'
    if receipt.exists():
        assert read(receipt) == proof, 'Archived holding-clock audit differs'
    else:
        write(receipt, proof)
    return public, proof


def compare(protocols, output):
    results = {}
    clock_proofs = {}
    for protocol in protocols:
        spec = read(protocol)
        public = ROOT / spec['report_directory']
        summary = read(public / 'summary.json')
        horizon = summary['hold_sessions']
        if horizon in (1, 3):
            public, proof = check_clocks(protocol)
            clock_proofs[horizon] = proof
        else:
            assert horizon == 5
            assert read(public / 'verification.json')['source_summary_sha256'] == sha(public / 'summary.json')
        file = public / 'case_results.json'
        assert summary['output_sha256'][str(file.relative_to(ROOT))] == sha(file)
        table = pd.DataFrame(read(file))
        results[horizon] = table[table.slippage_bps.eq(10)].pivot(index='signal_date', columns='model', values='net_return')
    assert set(results) == {1, 3, 5}
    for table in results.values():
        assert table.index.equals(results[5].index) and set(table.columns) == set(MODELS)
    shared = pd.concat(results, axis=1).dropna()
    comparisons = {}
    for horizon in (1, 3, 5):
        table = shared[horizon].reindex(columns=MODELS)
        comparisons[horizon] = dict(
            mean_net_return={model: float(table[model].mean()) for model in MODELS},
            positive_frequency={model: float(table[model].gt(0).mean()) for model in MODELS},
            negative_frequency={model: float(table[model].lt(0).mean()) for model in MODELS})
    write(ROOT / output, dict(status='COMMON_SETTLED_HOLDING_PERIOD_DIAGNOSTIC', computed_at=utcnow(),
                              scheduled=len(results[5]), matched=len(shared), slippage_bps=10,
                              decision_dates=shared.index.tolist(), clock_proofs=clock_proofs,
                              results=comparisons, input_protocol_sha256={p: sha(p) for p in protocols},
                              qualified_win_rate=None))
    print('Cross-horizon jointly settled cohorts:', len(shared), comparisons)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocols', nargs=3)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    compare(args.protocols, args.output)
