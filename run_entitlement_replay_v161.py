"""Apply exact record-date evidence and a verified pure cash distribution."""
from datetime import datetime, timezone
from decimal import Decimal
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
from asr_net_cohorts_v94 import BoundedFrames, COSTS, MODELS, cash_event, common_comparisons
from classify_exit_interval_v115 import eligible
import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
from run_certified_rights_v158 import RightsLedger, new_events as jiajia_events, parent as prior_ledger


class CombinedLedger(RightsLedger):
    """Admit the exact audited Tongfang cash event through the inherited cash path."""
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events = list(cash_events)
        mixed_events = list(mixed_events)
        accepted, = tongfang_cash()
        if any(e['event_id'].startswith('v160_') for e in mixed_events):
            raise ValueError('Tongfang has no share credit')
        if any(e['event_id'].startswith('v160_') and e != accepted for e in cash_events):
            raise ValueError('Unregistered Tongfang distribution')
        super().__init__(capital, sessions, cash_events, mixed_events)
        if accepted in cash_events:
            for field in ('ex_date','pay_date'):
                day = pd.Timestamp(accepted[field])
                if day <= self.calendar[-1] and day not in self.calendar:
                    raise ValueError('Missing Tongfang economic calendar session')


def tongfang_cash():
    source = 'reports_v3/asr_v160/entitlement_source_audit_20261119/source_verification.json'
    if sha(source) != '3bfa97e55e16636de106d9d61516e946db90f55504aae0ef3272490998f0e9bd':
        raise ValueError('Changed Tongfang source review')
    cash, = read(source)['accepted_events']
    if sha(cash['source_file']) != cash['primary_sha256']:
        raise ValueError('Changed Tongfang original')
    return [cash]
from asr_inherited_pauses_v96 import classify as classify_pauses, validate_facts
from run_rights_replay_v113 import rows, same_trace

ROOT = Path(__file__).resolve().parent


def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def read(path): return json.loads((ROOT / path).read_text())
def key(result): return tuple(result[k] for k in ('signal_date', 'model', 'slippage_bps'))


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False); out.write('\n')


def current_cases(spec):
    replacements = {}
    for source in spec['economic_sources'][1:]:
        with gzip.open(ROOT/source['path'],'rt') as stream:
            for line in stream:
                row=json.loads(line);replacements[key(row['result'])]=(row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),source['kind'])
    with gzip.open(ROOT/spec['economic_sources'][0]['path'],'rt') as original,gzip.open(ROOT/spec['parent_classifications'],'rt') as parents:
        for line,parent_line in zip(original,parents,strict=True):
            base,parent=json.loads(line),json.loads(parent_line)
            assert key(base['result'])==key(parent['result'])
            detail,digest,kind=replacements.get(key(parent['result']),(base,hashlib.sha256(line.encode()).hexdigest(),'v95a'))
            assert (parent['economic_source_kind'],parent['economic_case_line_sha256'])==(kind,digest)
            yield detail,parent,digest,hashlib.sha256(parent_line.encode()).hexdigest(),kind


def census(spec, events):
    possible, interruptions, scanned = [], [], 0
    for detail, parent, digest, parent_sha, kind in current_cases(spec):
        result = parent['result']; scanned += 1
        symbols = {r['symbol'] for r in detail.get('candidates', [])}
        targets = [e['event_key'] for e in events if e['symbol'] in symbols
                   and result['signal_date'] <= e['record_date'] <= result['end_date']]
        if targets:
            possible.append(dict(signal_date=result['signal_date'], model=result['model'],
                slippage_bps=result['slippage_bps'], event_keys=targets))
        stop = result.get('first_interruption')
        if stop and any((stop.get('symbol'), stop.get('ex_date')) == (e['symbol'], e['ex_date']) for e in events):
            interruptions.append(dict(signal_date=result['signal_date'], model=result['model'],
                slippage_bps=result['slippage_bps'], stop=stop))
    return dict(scanned_cases=scanned, possible_cases=possible, target_interruptions=interruptions,
        anchors=sorted({r['signal_date'] for r in possible}))


def classify(detail, buy_facts, sell_facts, interval, pauses, calendar):
    result, buy = classify_buys(detail, buy_facts)
    result, sell = classify_sells(dict(detail, result=result), sell_facts)
    remaining, interval_proofs = [], []
    for unknown in result['unknown_execution_inputs']:
        if eligible(detail, unknown, interval):
            interval_proofs.append(dict(**unknown, fact_id=interval['fact_id'], scope='EXACT_ZERO_FILL_SELL_INSIDE_REVIEWED_INTERVAL'))
        else: remaining.append(unknown)
    result['unknown_execution_inputs'] = remaining
    if not remaining: result['reasons'] = [r for r in result['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
    result, inherited = classify_pauses(dict(detail, result=result), pauses, calendar)
    for proof in inherited:
        orders = [o for o in detail['orders'] if (o['symbol'], o['date'], o['side'], o['reason']) ==
            (proof['symbol'], proof['date'], 'sell', proof['reason'])]
        assert len(orders) == 1 and orders[0]['status'] == 'BLOCKED' and orders[0]['filled_qty'] == 0
        assert all(orders[0].get(k) is None for k in ('price', 'notional', 'fees', 'cash_after'))
    if not result['reasons'] and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity']):
        assert not result['end_physical_shares'] and result['first_interruption'] is None
        assert all(c['active'] and c['paid'] and not c['remaining_qty'] and Decimal(c['locked_tax']) == Decimal(c['tax_paid']) for c in detail['claims'])
        pnl = Decimal(result['end_cash_cny']) - 200000
        assert sum((Decimal(b['net_pnl_cny']) for b in detail['batches']), Decimal(0)) == pnl
        result.update(state='RESOLVED_V135_PRIMARY_DATE_OVERLAY', net_pnl_cny=str(pnl),
            net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
    return result, dict(buy=buy, sell=sell, interval=interval_proofs, inherited=inherited)


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    assert spec['models'] == MODELS and spec['cost_scenarios_bps'] == COSTS
    audit = read(spec['source_audit'])
    assert audit['status'] == 'PASS_V160_TWO_RECORD_DATES_AND_TONGFANG_CASH'
    events = audit['verified_date_events']
    assert audit['protocol_sha256'] == sha(spec['source_protocol'])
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
    changes = []
    for event in events:
        mask = catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])
        assert mask.sum() == 1
        idx = catalog.index[mask][0]
        assert catalog.at[idx, 'record_date'] == event['record_date']
        assert catalog.at[idx, 'record_date_primary_verified'] == False
        catalog.at[idx, 'record_date_primary_verified'] = True
        changes.append(dict(event_key=event['event_key'], row=int(idx), record_date=event['record_date'],
            field='record_date_primary_verified', before=False, after=True,
            primary_announcement_id=event['primary_announcement_id']))
    catalog.to_csv(output / 'catalog.csv', index=False)
    write(output / 'catalog_changes.json', changes)
    factor, added = pd.read_csv(ROOT / source['factor_observations']), read(source['added_events'])
    cash = read(source['cash_events']) + [e for e in added if not e.get('literal_mixed_coefficients')]
    cash.append(cash_event(read(source['new_cash_review'])))
    events_for_ledger = (prior_ledger.prior_events() + prior_ledger.great_wall_events()
                         + prior_ledger.new_events() + jiajia_events() + tongfang_cash())
    cash += [e for e in events_for_ledger if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in added+events_for_ledger if e.get('literal_mixed_coefficients')]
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
        _, detail = sleeve.execute(sessions[index:], picks, model, bps, frames, catalog[catalog.symbol.isin(symbols)], ce, me, observations, suspension)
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
        date_only_events=len(events), new_http_requests=0, new_model_fits=0, new_unseen_return_samples=0,
        original_signals_unchanged=True, continuous_account=False, qualified_win_rate=None,
        whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for folder in (output,public) for p in folder.rglob('*') if p.is_file()})
    write(public / 'summary.json', summary)
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    print(json.dumps({k:v for k,v in summary.items() if k not in ('output_sha256','comparisons')}, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Historical replay is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline), patch.object(physical, 'SimulationLedger', CombinedLedger):
        run(sys.argv[1])
