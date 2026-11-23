"""Replay the preregistered approval-chain event across the original comparison."""
from datetime import datetime, timezone
import gzip
import json
import socket
import sys
from unittest.mock import patch

import pandas as pd

from asr_inherited_pauses_v96 import validate_facts
from asr_net_cohorts_v94 import BoundedFrames, COSTS, MODELS, cash_event, common_comparisons
from deferred_sleeve_v143 import execute
from derived_rights_settlement_v143 import audited_events, new_events
from run_cash_conservation_v139 import ROOT, census, classify, current_cases, key, read, sha, write
from run_rights_replay_v113 import rows, same_trace
from asr_forward_akshare_v80 import committed


def run(protocol):
    committed(ROOT / protocol)
    spec = read(protocol)
    for name, digest in spec['frozen_sha256'].items():
        if sha(name) != digest:
            raise ValueError('Changed replay input: ' + name)
    assert spec['models'] == MODELS and spec['cost_scenarios_bps'] == COSTS
    event, = new_events()
    scope = census(spec, [dict(event, event_key=event['symbol'] + ':' + event['ex_date'])])
    assert scope == read(spec['census']) and scope['scanned_cases'] == 6030
    assert scope['anchors'] == spec['anchors']
    output = ROOT / spec['data_directory']
    public = ROOT / spec['report_directory']
    if output.exists() or public.exists():
        raise FileExistsError('Write-once replay')
    output.mkdir(parents=True)
    public.mkdir(parents=True)
    source = read(spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'], parse_dates=['date']).date)
    sessions = sessions[(sessions >= source['start']) & (sessions <= source['end'])]
    scores = pd.read_parquet(ROOT / source['scores'])
    catalog = pd.read_csv(ROOT / spec['catalog'])
    factors = pd.read_csv(ROOT / source['factor_observations'])
    added = read(source['added_events']) + audited_events()
    cash = read(source['cash_events']) + [cash_event(read(source['new_cash_review']))]
    cash += [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in added if e.get('literal_mixed_coefficients')]
    pause_rows = pd.read_csv(ROOT / spec['suspension_evidence']).fillna('')
    pause_rows = pause_rows[pause_rows.leg.eq('exit') & pause_rows.exit_evidence_origin.isin(['PRIMARY', 'SUPPLEMENT'])
        & pause_rows.exit_scope.eq('AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')]
    suspension = {k:g.to_dict('records') for k,g in pause_rows.groupby(['signal_date', 'symbol'])}
    buys, sells = read(spec['buy_facts']), read(spec['sell_facts'])
    interval = read(spec['interval_audit'])['fact']
    pauses = read(spec['pause_bindings'])['facts']
    assert validate_facts(pauses) == dict(source_documents=18, source_pages=19, quote_spans=20)
    frames, records, merged = BoundedFrames(), [], []
    exposed = {key(row) for row in scope['possible_cases']}
    for old, parent, economic_hash, parent_hash, kind in current_cases(spec):
        prior = parent['result']
        identity = key(prior)
        anchor, model, bps = identity
        if anchor not in spec['anchors']:
            merged.append(prior)
            continue
        index = sessions.get_loc(pd.Timestamp(anchor))
        assert index % 5 == 0
        picks = scores[scores.date.eq(anchor)]
        symbols = set().union(*(set(picks.sort_values([m, 'symbol'], ascending=[False, True]).head(20).symbol)
            for m in MODELS))
        ce = [e for e in cash if e['symbol'] in symbols and e['record_date'] >= anchor]
        me = [e for e in mixed if e['symbol'] in symbols and e['record_date'] >= anchor]
        observations = factors[factors.symbol.isin(symbols) & factors.observed_date.ge(anchor)].to_dict('records')
        _, detail = execute(sessions[index:], picks, model, bps, frames, catalog[catalog.symbol.isin(symbols)],
            ce, me, observations, suspension)
        unchanged = same_trace(old, detail)
        cutoff = event['record_date'] if identity in exposed else None
        if unchanged:
            result, proofs = prior, dict(buy=[], sell=[], interval=[], inherited=[])
        else:
            assert cutoff is not None and old['candidates'] == detail['candidates']
            for field in ('orders', 'equity'):
                assert rows([r for r in old[field] if r['date'] < cutoff]) == rows([r for r in detail[field] if r['date'] < cutoff])
            result, proofs = classify(detail, buys, sells, interval, pauses, sessions)
            if result['net_return'] is not None:
                result['state'] = 'RESOLVED_V143_APPROVED_CASH'
        if prior['net_return'] is not None:
            assert unchanged and result == prior
        records.append(dict(result=result, replay_detail=detail, parent_classification_line_sha256=parent_hash,
            prior_economic_source_kind=kind, prior_economic_case_line_sha256=economic_hash,
            original_economic_trace_unchanged=unchanged, earliest_possible_change_record_close=cutoff,
            freshly_checked_opening_explanations=proofs))
        merged.append(result)
    assert len(records) == spec['expected_replays'] and len(merged) == 6030
    assert {key(r['result']) for r in records} == {(a,m,b) for a in spec['anchors'] for m in MODELS for b in COSTS}
    packet = output / 'cases.jsonl.gz'
    with packet.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
        for record in records:
            stream.write((json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
    results = public / 'case_results.json'
    write(results, merged)
    summary = dict(phase=spec['phase'], finished_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
        account_replays=len(records), changed_traces=sum(not r['original_economic_trace_unchanged'] for r in records),
        total_cases=len(merged), resolved_cases=sum(r['net_return'] is not None for r in merged),
        comparisons=common_comparisons(merged), new_model_fits=0, new_http_requests=0, new_unseen_return_samples=0,
        qualified_win_rate=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in (packet, results)})
    write(public / 'summary.json', summary)
    print({k:v for k,v in summary.items() if k not in ('output_sha256', 'comparisons')})


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must stay offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
