"""Apply one audited interval only to exact zero-fill SELLs in current traces."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from asr_net_cohorts_v94 import common_comparisons

ROOT = Path(__file__).resolve().parent


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def digest_result(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def eligible(detail, unknown, fact):
    if not (unknown['symbol'] == fact['symbol'] and unknown['reason'] == 'MISSING_CURRENT_BAR'
            and fact['start_date'] <= unknown['date'] < fact['end_date']):
        return False
    orders = [o for o in detail['orders'] if (o['symbol'], o['date'], o['side']) == (unknown['symbol'], unknown['date'], 'sell')]
    if len(orders) != 1: return False
    order = orders[0]
    return (order['filled_qty'] == 0 and order['status'] == 'BLOCKED' and order['reason'] == unknown['reason']
            and all(order.get(k) is None for k in ('price', 'notional', 'fees', 'cash_after')))


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, s in spec['frozen_sha256'].items(): assert sha(p) == s, p
    source = read(spec['source_audit'])
    assert source['status'] == 'PASS_V114A_OPEN_START_AND_EXCLUSIVE_RESUMPTION_ORIGINAL_PDFS'
    assert source['previous_session_requirement_waived'] is False
    fact = source['fact']
    out, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if out.exists() or public.exists(): raise FileExistsError('Never overwrite a classification run')
    out.mkdir(parents=True); public.mkdir(parents=True)
    replacements = {}
    with gzip.open(ROOT / spec['rights_cases'], 'rt') as stream:
        for line in stream:
            row = json.loads(line)
            key = tuple(row['result'][k] for k in ('signal_date','model','slippage_bps'))
            replacements[key] = (row['replay_detail'], hashlib.sha256(line.encode()).hexdigest())
    parents = read(spec['parent_results'])
    results, explained_count, newly = [], 0, 0
    with gzip.open(ROOT / spec['original_cases'], 'rt') as original, (out / 'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as output:
        for old_line, parent in zip(original, parents, strict=True):
            old = json.loads(old_line)
            key = tuple(parent[k] for k in ('signal_date','model','slippage_bps'))
            assert key == tuple(old['result'][k] for k in ('signal_date','model','slippage_bps'))
            detail, economic_sha = replacements.get(key, (old, hashlib.sha256(old_line.encode()).hexdigest()))
            result, proofs = deepcopy(parent), []
            remaining = []
            for unknown in parent.get('unknown_execution_inputs', []):
                if eligible(detail, unknown, fact):
                    proofs.append(dict(**unknown, fact_id=fact['fact_id'], scope='EXACT_ZERO_FILL_SELL_INSIDE_REVIEWED_INTERVAL'))
                else: remaining.append(unknown)
            if proofs:
                result['unknown_execution_inputs'] = remaining
                if not remaining:
                    result['reasons'] = [r for r in result['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
                if not result['reasons'] and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity']):
                    assert not result['end_physical_shares'] and result['first_interruption'] is None
                    assert all(c['active'] and c['paid'] and not c['remaining_qty'] and D(c['locked_tax']) == D(c['tax_paid']) for c in detail['claims'])
                    pnl = D(result['end_cash_cny']) - 200000
                    assert sum((D(b['net_pnl_cny']) for b in detail['batches']), D(0)) == pnl
                    result.update(state='RESOLVED_V115_AUDITED_INTERVAL_NO_SALE', net_pnl_cny=str(pnl),
                                  net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
            newly += parent['net_return'] is None and result['net_return'] is not None
            explained_count += len(proofs)
            results.append(result)
            row = dict(result=result, no_sale_explanations=proofs, parent_result_sha256=digest_result(parent),
                       economic_source_kind='v113' if key in replacements else 'v95a',
                       economic_case_line_sha256=economic_sha, execution_replayed=False,
                       original_economic_trace_unchanged=True)
            output.write((json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
    assert len(results) == 6030
    summary = dict(phase=spec['phase'], finished_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
        source_audit_sha256=sha(spec['source_audit']), case_records=6030, explained_inputs=explained_count,
        newly_resolved_cases=newly, resolved_cases=sum(r['net_return'] is not None for r in results),
        comparisons=common_comparisons(results), new_account_replays=0, new_fills=0, new_http_requests=0,
        new_model_fits=0, new_unseen_return_samples=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, output_sha256={str(p.relative_to(ROOT)):sha(p) for p in out.rglob('*') if p.is_file()})
    with (public / 'summary.json').open('x') as file:
        json.dump(summary, file, ensure_ascii=False, indent=2, allow_nan=False);file.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('output_sha256','comparisons')}, ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
