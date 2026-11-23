"""Replay two source-verified Shanghai cash events on the latest ledger."""
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

import physical_replay_v139 as physical
from asr_inherited_pauses_v96 import validate_facts
from asr_net_cohorts_v94 import BoundedFrames, COSTS, MODELS, cash_event, common_comparisons
from deferred_sleeve_v139 import execute
from run_modern_cash_batch_v177 import ModernCashLedger, audited_events as earlier_events
from run_cash_conservation_v139 import ROOT, census, classify, current_cases, key, read, sha, write
from run_rights_replay_v113 import rows, same_trace

SOURCE = 'reports_v3/asr_v182/shanghai_cash_audit_20261119/source_verification.json'
SOURCE_SHA = 'fac19b5572245fff6d1e8a8c8160c5e9837aeaf04a241819f0124e7b514f7ecc'


def new_events():
    if sha(SOURCE) != SOURCE_SHA:
        raise ValueError('Changed modern cash source audit')
    evidence = read(SOURCE)
    if evidence['status'] != 'PASS_V182_TWO_SHANGHAI_ADOPTED_CASH_EVENTS':
        raise ValueError('Unverified modern cash terms')
    events = evidence['accepted_events']
    for event in events:
        if sha(event['source_file']) != event['primary_sha256']:
            raise ValueError('Changed implementation source')
        if any(event[k] != '0' for k in ('bonus_per_share','transfer_per_share')) or event['tax_regime'] != 'modern':
            raise ValueError('Modern source is outside the verified pure cash scope')
    return events


class ShanghaiCashLedger(ModernCashLedger):
    def __init__(self,capital,sessions,cash_events,mixed_events=()):
        cash_events,mixed_events = list(cash_events),list(mixed_events)
        verified = new_events()
        if any(e['event_id'].startswith('v182_') for e in mixed_events):
            raise ValueError('Verified pure cash must stay out of share-credit accounting')
        if any(e['event_id'].startswith('v182_') and e not in verified for e in cash_events):
            raise ValueError('Modern terms differ from the exact approved issuer source')
        super().__init__(capital,sessions,cash_events,mixed_events)
        for event in cash_events:
            if event in verified:
                day = pd.Timestamp(event['pay_date'])
                if day <= self.calendar[-1] and day not in self.calendar:
                    raise ValueError('Modern cash payment missing from the observed calendar')


def audited_events():
    return earlier_events() + new_events()


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    assert spec['models'] == MODELS and spec['cost_scenarios_bps'] == COSTS
    events = [dict(e, event_key=e['symbol'] + ':' + e['ex_date']) for e in new_events()]
    scope = census(spec, events)
    assert scope == read(spec['census']) and scope['scanned_cases'] == 6030
    assert scope['anchors'] == spec['anchors'] and len(spec['anchors']) * 9 == spec['expected_replays']
    output, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if output.exists() or public.exists(): raise FileExistsError('Write-once replay')
    output.mkdir(parents=True); public.mkdir(parents=True)
    source = read(spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'], parse_dates=['date']).date)
    sessions = sessions[(sessions >= source['start']) & (sessions <= source['end'])]
    scores = pd.read_parquet(ROOT / source['scores'])
    catalog = pd.read_csv(ROOT / spec['catalog'])
    factor, added = pd.read_csv(ROOT / source['factor_observations']), read(source['added_events'])
    cash = read(source['cash_events']) + [e for e in added if not e.get('literal_mixed_coefficients')]
    cash.append(cash_event(read(source['new_cash_review'])))
    cash += [e for e in audited_events() if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in added if e.get('literal_mixed_coefficients')] + [e for e in audited_events() if e.get('literal_mixed_coefficients')]
    evidence = pd.read_csv(ROOT / spec['suspension_evidence']).fillna('')
    evidence = evidence[evidence.leg.eq('exit') & evidence.exit_evidence_origin.isin(['PRIMARY','SUPPLEMENT'])
        & evidence.exit_scope.eq('AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')]
    suspension = {k:g.to_dict('records') for k, g in evidence.groupby(['signal_date','symbol'])}
    buy_facts, sell_facts = read(spec['buy_facts']), read(spec['sell_facts'])
    interval = read(spec['interval_audit'])['fact']
    pauses = read(spec['pause_bindings'])['facts']
    assert len(pauses) == 9 and validate_facts(pauses) == dict(source_documents=18, source_pages=19, quote_spans=20)
    frames, records, merged = BoundedFrames(), [], []
    event_map = {e['event_key']:e for e in events}
    potential = {key(r):r['event_keys'] for r in scope['possible_cases']}
    for old, parent, economic_sha, parent_sha, kind in current_cases(spec):
        prior = parent['result']; ident = key(prior); anchor, model, bps = ident
        if anchor not in spec['anchors']:
            merged.append(prior); continue
        index = sessions.get_loc(pd.Timestamp(anchor)); assert index % 5 == 0
        picks = scores[scores.date.eq(anchor)]
        symbols = set().union(*(set(picks.sort_values([m,'symbol'], ascending=[False,True]).head(20).symbol) for m in MODELS))
        ce = [e for e in cash if e['symbol'] in symbols and e['record_date'] >= anchor]
        me = [e for e in mixed if e['symbol'] in symbols and e['record_date'] >= anchor]
        observations = factor[factor.symbol.isin(symbols) & factor.observed_date.ge(anchor)].to_dict('records')
        _, detail = execute(sessions[index:], picks, model, bps, frames, catalog[catalog.symbol.isin(symbols)], ce, me, observations, suspension)
        unchanged = same_trace(old, detail)
        cutoff = min((event_map[e]['record_date'] for e in potential.get(ident, [])), default=None)
        if unchanged:
            result, proofs = prior, dict(buy=[],sell=[],interval=[],inherited=[])
        else:
            assert cutoff is not None
            assert old['candidates'] == detail['candidates']
            for field in ('orders','equity'):
                assert rows([r for r in old[field] if r['date'] < cutoff]) == rows([r for r in detail[field] if r['date'] < cutoff])
            assert [j for j in old['simulated_journal'] if j['date'] < cutoff] == [j for j in detail['simulated_journal'] if j['date'] < cutoff]
            result, proofs = classify(detail, buy_facts, sell_facts, interval, pauses, sessions)
        if prior['net_return'] is not None:
            assert unchanged and result == prior
        records.append(dict(result=result, replay_detail=detail, parent_classification_line_sha256=parent_sha,
            prior_economic_source_kind=kind, prior_economic_case_line_sha256=economic_sha,
            original_economic_trace_unchanged=unchanged, earliest_possible_change_record_close=cutoff,
            freshly_checked_opening_explanations=proofs))
        merged.append(result)
        if len(records) % 9 == 0:
            print(json.dumps(dict(completed_replays=len(records), anchor=anchor), ensure_ascii=False), flush=True)
    assert len(records) == spec['expected_replays'] and len(merged) == 6030
    with (output / 'cases.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
        for record in records:
            stream.write((json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',',':')) + '\n').encode())
    write(public / 'case_results.json', merged)
    summary = dict(phase=spec['phase'], finished_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
        account_replays=len(records), traces_unchanged=sum(r['original_economic_trace_unchanged'] for r in records),
        changed_traces=sum(not r['original_economic_trace_unchanged'] for r in records), total_cases=len(merged),
        resolved_cases=sum(r['net_return'] is not None for r in merged), comparisons=common_comparisons(merged),
        added_complete_issuer_events=len(events), new_http_requests=0, new_model_fits=0, new_unseen_return_samples=0,
        original_signals_unchanged=True, continuous_account=False, qualified_win_rate=None,
        whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for folder in (output,public) for p in folder.rglob('*') if p.is_file()})
    write(public / 'summary.json', summary)
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    print(json.dumps({k:v for k,v in summary.items() if k not in ('output_sha256','comparisons')}, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Historical replay is offline')
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(physical, 'SimulationLedger', ShanghaiCashLedger)):
        run(sys.argv[1])
