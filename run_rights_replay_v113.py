"""Preregistered two-anchor, three-model replay; old traces remain immutable."""
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

from asr_bulk_entry_v104a import batch_classify as classify_buys
from asr_exact_no_sale_v107 import batch_classify as classify_sells
from asr_net_cohorts_v94 import BoundedFrames, COSTS, MODELS, cash_event, clean, common_comparisons
from deferred_sleeve_v113 import execute
from derived_rights_settlement_v113 import audited_events

ROOT = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def canonical(value):
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    return value


def rows(value):
    result = deepcopy(value)
    for r in result:
        if r.get('stale_marks_json') is not None:
            r['stale_marks_json'] = sorted(json.loads(r['stale_marks_json']), key=lambda x: x['symbol'])
    return canonical(result)


def prefix(old, new, cutoff):
    assert old['candidates'] == new['candidates']
    assert rows(old['orders']) == rows([r for r in new['orders'] if r['date'] <= cutoff])
    assert rows([r for r in old['equity'] if r['date'] < cutoff]) == rows([r for r in new['equity'] if r['date'] < cutoff])
    assert old['simulated_journal'] == new['simulated_journal'][:len(old['simulated_journal'])]


def same_trace(old, new):
    for key in ('equity', 'orders'):
        if rows(old[key]) != rows(new[key]):
            return False
    return all(canonical(old[k]) == canonical(new[k]) for k in (
        'batches', 'candidates', 'simulated_journal', 'claims', 'physical_lots', 'tax_lots', 'h5_state'))


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    assert spec['models'] == MODELS and spec['cost_scenarios_bps'] == COSTS
    tests = read(spec['test_receipt'])
    assert tests['successful'] is True and tests['tests_run'] == 10
    out, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if out.exists() or public.exists():
        raise FileExistsError('Never overwrite any replay attempt')
    out.mkdir(parents=True); public.mkdir(parents=True)
    source = read(spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'], parse_dates=['date']).date)
    sessions = sessions[(sessions >= source['start']) & (sessions <= source['end'])]
    scores = pd.read_parquet(ROOT / source['scores'])
    catalog = pd.read_csv(ROOT / source['catalog'])
    factor = pd.read_csv(ROOT / source['factor_observations'])
    added = read(source['added_events'])
    cash = read(source['cash_events']) + [e for e in added if not e.get('literal_mixed_coefficients')]
    cash.append(cash_event(read(source['new_cash_review'])))
    mixed = [e for e in added if e.get('literal_mixed_coefficients')]
    new = audited_events()
    evidence = pd.read_csv(ROOT / spec['suspension_evidence']).fillna('')
    evidence = evidence[evidence.leg.eq('exit') & evidence.exit_evidence_origin.isin(['PRIMARY', 'SUPPLEMENT']) & evidence.exit_scope.eq('AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')]
    facts = {key:g.to_dict('records') for key, g in evidence.groupby(['signal_date', 'symbol'])}
    buy_facts, sell_facts = read(spec['buy_facts']), read(spec['sell_facts'])
    frames = BoundedFrames()
    replacements, records, census = {}, [], []
    with gzip.open(ROOT / spec['original_cases'], 'rt') as old_rows, gzip.open(ROOT / spec['parent_classifications'], 'rt') as parent_rows:
        for line, parent_line in zip(old_rows, parent_rows, strict=True):
            old, parent = json.loads(line), json.loads(parent_line)
            assert parent['source_case_line_sha256'] == hashlib.sha256(line.encode()).hexdigest()
            stop = old['result'].get('first_interruption')
            if stop and any((stop.get('symbol'), stop.get('record_date'), stop.get('ex_date')) == (e['symbol'], e['record_date'], e['ex_date']) for e in new):
                census.append({k:old['result'][k] for k in ('signal_date', 'model', 'slippage_bps')})
            anchor = old['result']['signal_date']
            if anchor not in spec['anchors']:
                continue
            model, bps = old['result']['model'], old['result']['slippage_bps']
            index = sessions.get_loc(pd.Timestamp(anchor))
            assert index % 5 == 0
            picks = scores[scores.date.eq(anchor)]
            symbols = set().union(*(set(picks.sort_values([m, 'symbol'], ascending=[False, True]).head(20).symbol) for m in MODELS))
            ce = [e for e in cash if e['symbol'] in symbols and e['record_date'] >= anchor]
            me = [e for e in mixed + new if e['symbol'] in symbols and e['record_date'] >= anchor]
            observations = factor[factor.symbol.isin(symbols) & factor.observed_date.ge(anchor)].to_dict('records')
            _, detail = execute(sessions[index:], picks, model, bps, frames, catalog[catalog.symbol.isin(symbols)], ce, me, observations, facts)
            unchanged = same_trace(old, detail)
            if unchanged:
                result, explanations = parent['result'], []
            else:
                assert stop and stop['reason'] == 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE'
                assert any(stop['symbol'] == e['symbol'] and stop['record_date'] == e['record_date'] for e in new)
                prefix(old, detail, stop['date'])
                # Recheck fact applicability on the NEW orders, never copy old classifications.
                result, buy_proofs = classify_buys(detail, buy_facts)
                working = dict(detail, result=result)
                result, sell_proofs = classify_sells(working, sell_facts)
                explanations = dict(buy=buy_proofs, sell=sell_proofs)
                if result['net_return'] is not None:
                    result['state'] = 'RESOLVED_V113_AUDITED_RIGHTS_TERMS'
            if parent['result']['net_return'] is not None:
                assert unchanged and result == parent['result']
            ident = (anchor, model, bps)
            assert ident not in replacements
            replacements[ident] = result
            records.append(dict(result=result, replay_detail=detail,
                original_case_line_sha256=hashlib.sha256(line.encode()).hexdigest(),
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),
                original_economic_trace_unchanged=unchanged, freshly_checked_opening_explanations=explanations))
            print(json.dumps(dict(signal_date=anchor, model=model, bps=bps, unchanged=unchanged,
                                 state=result['state'], interruption=result['first_interruption'], unknown=len(result['unknown_execution_inputs'])), ensure_ascii=False), flush=True)
    assert census == spec['event_interruption_census']
    assert sorted({r['signal_date'] for r in census}) == spec['anchors']
    assert len(records) == spec['expected_replays'] == 18
    with (out / 'cases.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
        for record in records:
            stream.write((json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
    merged = []
    with gzip.open(ROOT / spec['parent_classifications'], 'rt') as stream:
        for line in stream:
            result = json.loads(line)['result']
            key = tuple(result[k] for k in ('signal_date', 'model', 'slippage_bps'))
            merged.append(replacements.get(key, result))
    assert len(merged) == 6030
    write(public / 'case_results.json', merged)
    summary = dict(phase=spec['phase'], protocol_sha256=sha(protocol), finished_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        account_replays=len(records), traces_unchanged=sum(r['original_economic_trace_unchanged'] for r in records),
        changed_traces=sum(not r['original_economic_trace_unchanged'] for r in records),
        total_cases=len(merged), resolved_cases=sum(r['net_return'] is not None for r in merged),
        comparisons=common_comparisons(merged), original_signals_unchanged=True,
        new_model_fits=0, new_http_requests=0, new_unseen_return_samples=0,
        historical_results_previously_observed=True, continuous_account=False,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for folder in (out, public) for p in folder.rglob('*') if p.is_file()})
    write(public / 'summary.json', summary)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Historical replay is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
