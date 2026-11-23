"""Explain an original zero-fill BUY using literal opening-state evidence only."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from unittest.mock import patch

import pymupdf

from asr_net_cohorts_v94 import common_comparisons

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def validate_binding(binding):
    assert binding['symbol'] == 'sz000661' and binding['opening_date'] == '2013-05-20'
    assert binding['original_signal_pit_available'] is False and binding['actual_broker_or_full_PIT_certified'] is False
    assert sha(ROOT / binding['catalog_file']) == binding['catalog_sha256']
    catalog = read(ROOT / binding['catalog_file'])
    assert catalog['directory_complete'] and catalog['symbol'] == binding['symbol']
    proof = binding['proof']
    assert proof['announcement_id'] == '62510004' and proof['page'] == 1
    assert sha(ROOT / proof['source_file']) == proof['source_sha256']
    assert sha(ROOT / proof['visual_file']) == proof['visual_sha256']
    with pymupdf.open(ROOT / proof['source_file']) as doc:
        assert len(doc) == 1
        text = ''.join(doc[0].get_text().split())
    assert re.search('证券代码[：:]*000661', text[:200])
    assert hashlib.sha256(text.encode()).hexdigest() == proof['compact_page_sha256']
    assert text[proof['start']:proof['end']] == proof['quote'] == '自2013年5月20日开市起停牌'
    rows = [r for r in catalog['rows'] if r['announcement_id'] == proof['announcement_id']]
    assert len(rows) == 1 and rows[0]['published_date'] == proof['published_date'] == '2013-05-21'
    assert rows[0]['url'] == proof['url']
    return dict(fact_id='v101_sz000661_explicit_open', symbol=binding['symbol'],
                exact_opening_date=binding['opening_date'], original_binding=binding)


def classify(detail, fact):
    old = detail['result']
    result = deepcopy(old)
    if old['state'] == 'IMMATURE_H5_AT_FROZEN_END':
        return result, []
    remaining, explained = [], []
    for unknown in old['unknown_execution_inputs']:
        symbol, day, reason = (unknown[k] for k in ('symbol', 'date', 'reason'))
        orders = [o for o in detail['orders'] if o['symbol'] == symbol and o['date'] == day and o['side'] == 'buy']
        candidates = [c for c in detail['candidates'] if c['symbol'] == symbol and c['entry_date'] == day]
        eligible = (symbol == fact['symbol'] and day == fact['exact_opening_date']
                    and reason in ('ENTRY_BAR_MISSING', 'MISSING_CURRENT_BAR')
                    and len(orders) == len(candidates) == 1)
        if eligible:
            order, candidate = orders[0], candidates[0]
            eligible = (order['filled_qty'] == 0 and order['status'] == 'BLOCKED'
                        and order['reason'] == candidate['status'] == 'MISSING_CURRENT_BAR'
                        and candidate['batch_id'] is None
                        and all(order[k] is None for k in ('batch_id', 'price', 'notional', 'fees', 'cash_after'))
                        and not any(b['symbol'] == symbol for b in detail['batches']))
        if eligible:
            explained.append(dict(symbol=symbol, date=day, reason=reason, fact_id=fact['fact_id'],
                claim='REVIEWED_ORIGINAL_REJECTED_BUY_NO_NEW_FILL_OR_CASH_REALLOCATION'))
        else:
            remaining.append(unknown)
    result['unknown_execution_inputs'] = remaining
    if not remaining:
        result['reasons'] = [r for r in result['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
    resolved = not result['reasons'] and all(r['state'] == 'KNOWN_DIAGNOSTIC' for r in detail['equity'])
    if resolved and old['net_return'] is None:
        assert not result['end_physical_shares'] and result['first_interruption'] is None
        assert all(c['active'] and c['paid'] and not c['remaining_qty']
                   and Decimal(c['locked_tax']) == Decimal(c['tax_paid']) for c in detail['claims'])
        pnl = Decimal(result['end_cash_cny']) - Decimal(200000)
        assert sum((Decimal(b['net_pnl_cny']) for b in detail['batches']), Decimal(0)) == pnl
        result.update(state='RESOLVED_V101_ORIGINAL_REJECTED_BUY', net_pnl_cny=str(pnl),
                      net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
    return result, explained


def run(protocol):
    spec = read(ROOT / protocol)
    for p, h in spec['frozen_sha256'].items():
        assert sha(ROOT / p) == h, p
    assert {n: version(n) for n in spec['versions']} == spec['versions']
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    output, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if output.exists() or public.exists():
        raise FileExistsError('No overwrite')
    fact = validate_binding(read(ROOT / spec['binding']))
    output.mkdir(parents=True)
    public.mkdir(parents=True)
    write(output / 'validated_facts.json', [fact])
    results, reclassified, newly = [], 0, 0
    with (gzip.open(ROOT / spec['v95a_cases'], 'rt') as original,
          gzip.open(ROOT / spec['parent_classifications'], 'rt') as parent,
          (output / 'classifications.jsonl.gz').open('xb') as raw,
          gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream):
        for line in original:
            detail = json.loads(line)
            parent_line = next(parent)
            prior = json.loads(parent_line)
            digest = hashlib.sha256(line.encode()).hexdigest()
            assert prior['source_case_line_sha256'] == digest
            detail['result'] = prior['result']
            result, proofs = classify(detail, fact)
            reclassified += len(proofs)
            newly += prior['result']['net_return'] is None and result['net_return'] is not None
            results.append(result)
            record = dict(result=result, new_no_buy_explanations=proofs, source_case_line_sha256=digest,
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),
                execution_replayed=False, original_economic_trace_unchanged=True)
            stream.write((json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
        assert next(parent, None) is None
    assert len(results) == 6030
    write(public / 'case_results.json', results)
    write(public / 'summary.json', dict(phase='v101-explicit-opening-rejected-buy-classification',
        finished_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(ROOT / protocol), case_records=len(results), reclassified_unknown_inputs=reclassified,
        newly_resolved_cases=newly, comparisons=common_comparisons(results), new_http_requests=0,
        account_replays=0, new_fills=0, new_model_fits=0, unseen_return_samples=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)): sha(p) for base in (output, public)
                       for p in base.rglob('*') if p.is_file()}))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Classification is offline')
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline)):
        run(sys.argv[1])
