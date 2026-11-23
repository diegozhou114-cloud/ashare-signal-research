"""v107: exact-opening evidence for original rejected SELLs; no new execution."""
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

from decimal import Decimal
from asr_net_cohorts_v94 import common_comparisons

ROOT = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def batch_classify(detail, facts):
    old = detail['result']
    result, explained = deepcopy(old), []
    if old['state'] == 'IMMATURE_H5_AT_FROZEN_END':
        return result, explained
    by_key = {(f['symbol'], f['exact_opening_date']): f for f in facts}
    remaining = []
    for u in old['unknown_execution_inputs']:
        symbol, day, reason = u['symbol'], u['date'], u['reason']
        orders = [o for o in detail['orders'] if o['symbol'] == symbol and o['date'] == day and o['side'] == 'sell']
        eligible = ((symbol, day) in by_key and reason == 'MISSING_CURRENT_BAR' and len(orders) == 1)
        if eligible:
            o = orders[0]
            eligible = (o['filled_qty'] == 0 and o['status'] == 'BLOCKED' and o['reason'] == reason and
                        all(o[k] is None for k in ['price', 'notional', 'fees', 'cash_after']))
        if eligible:
            fact = by_key[(symbol, day)]
            explained.append(dict(symbol=symbol, date=day, reason=reason, checked_suspended_date=day,
                fact_id=fact['fact_id'], claim='REVIEWED_ORIGINAL_REJECTED_SELL_NO_NEW_FILL_OR_QUOTE'))
        else:
            remaining.append(u)
    fact_order = {f['fact_id']: i for i, f in enumerate(facts)}
    explained.sort(key=lambda p: fact_order[p['fact_id']])
    result['unknown_execution_inputs'] = remaining
    if not remaining:
        result['reasons'] = [r for r in result['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
    resolved = not result['reasons'] and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity'])
    if resolved and old['net_return'] is None:
        assert not result['end_physical_shares'] and result['first_interruption'] is None
        assert all(c['active'] and c['paid'] and not c['remaining_qty'] and
                   Decimal(c['locked_tax']) == Decimal(c['tax_paid']) for c in detail['claims'])
        pnl = Decimal(result['end_cash_cny']) - Decimal(200000)
        assert sum((Decimal(b['net_pnl_cny']) for b in detail['batches']), Decimal(0)) == pnl
        result.update(state='RESOLVED_V107_ORIGINAL_REJECTED_SELL', net_pnl_cny=str(pnl),
                      net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
    return result, explained


def run(protocol):
    spec = read(protocol)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    assert {n: version(n) for n in spec['versions']} == spec['versions']
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    receipt = read(spec['source_verification'])
    facts = read(spec['audited_facts'])
    assert receipt['status'] == 'PASS_ALL_17_PRIMARY_SOURCE_ASSOCIATIONS_AND_15_NO_SALE_OPENING_FACTS'
    assert receipt['audited_opening_facts_sha256'] == sha(spec['audited_facts'])
    assert len(facts) == len({(f['symbol'], f['exact_opening_date']) for f in facts}) == 15
    assert facts == sorted(facts, key=lambda f: (f['exact_opening_date'], f['symbol']))
    for fact in facts:
        assert fact['source_status'] == 'PASS_ORIGINAL_CATALOG_PDF_IDENTITY_AND_EXACT_OPENING_BOUND'
        assert fact['retrospective_only'] is True and fact['independent_source_audit_required'] is False
        assert fact['original_signal_pit_available'] is fact['actual_broker_or_full_PIT_certified'] is False
        assert fact['original_signal_or_economics_changed'] is False
    output, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if output.exists() or public.exists():
        raise FileExistsError('Never overwrite a classification experiment')
    output.mkdir(parents=True)
    public.mkdir(parents=True)
    write(output / 'validated_facts.json', facts)
    results, reclassified, newly = [], 0, 0
    with (gzip.open(ROOT / spec['v95a_cases'], 'rt') as original,
          gzip.open(ROOT / spec['parent_classifications'], 'rt') as parent,
          (output / 'classifications.jsonl.gz').open('xb') as raw,
          gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream):
        for line in original:
            detail, parent_line = json.loads(line), next(parent)
            prior = json.loads(parent_line)
            digest = hashlib.sha256(line.encode()).hexdigest()
            assert prior['source_case_line_sha256'] == digest
            detail['result'] = prior['result']
            result, proofs = batch_classify(detail, facts)
            reclassified += len(proofs)
            newly += prior['result']['net_return'] is None and result['net_return'] is not None
            results.append(result)
            record = dict(result=result, new_no_sale_explanations=proofs, source_case_line_sha256=digest,
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),
                execution_replayed=False, original_economic_trace_unchanged=True)
            stream.write((json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
            if len(results) % 1200 == 0:
                print(dict(cases=len(results)), flush=True)
        assert next(parent, None) is None
    assert len(results) == 6030
    write(public / 'case_results.json', results)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    summary = dict(phase=spec['phase'], finished_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), source_verification_sha256=sha(spec['source_verification']),
        case_records=len(results), reclassified_unknown_inputs=reclassified, newly_resolved_cases=newly,
        comparisons=common_comparisons(results), new_http_requests=0, account_replays=0, new_fills=0,
        new_model_fits=0, unseen_return_samples=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, output_sha256={str(p.relative_to(ROOT)): sha(str(p.relative_to(ROOT)))
            for base in (output, public) for p in base.rglob('*') if p.is_file()})
    write(public / 'summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'output_sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Classification is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
