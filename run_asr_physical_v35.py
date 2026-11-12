"""Run all twelve frozen policies; preserve unresolved suffixes and every signal."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import time

import pandas as pd

from asr_inputs_v35 import INPUT, OUT, PUB, registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar
from asr_validation_v11 import NAMES, entry_overlay
from physical_replay_v35 import PhysicalReplay


class FrozenFrames:
    def __init__(self):
        manifest = json.loads((INPUT/'manifest.json').read_text())
        self.sources = {r['symbol']: r['bars'] for r in manifest['results'] if r['ok']}
        self.cases = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())['exit_cases']
        self.cache = {}

    def __getitem__(self, symbol):
        if symbol not in self.cache:
            source = self.sources[symbol]
            if sha(INPUT/source['file']) != source['sha256']:
                raise ValueError('Changed raw input: '+symbol)
            b = pd.read_parquet(INPUT/source['file'])
            b = entry_overlay(b, symbol, self.cases)
            self.cache[symbol] = b.set_index('date').sort_index()
        return self.cache[symbol]


def json_value(value):
    if isinstance(value, dict):
        return {k: json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, pd.Timestamp):
        return str(value.date())
    return value


def run():
    started = time.monotonic()
    if (PUB/'summary.json').exists():
        raise FileExistsError('Existing successful v35 run')
    registered_inputs()
    audit = json.loads((PUB/'input_readiness.json').read_text())
    for name, expected in audit['output_sha256'].items():
        if sha(ROOT/name) != expected:
            raise ValueError('Changed audited input: '+name)
    sessions = calendar()
    scores = pd.read_parquet(OUT/'scores.parquet')
    catalog = pd.read_csv(PUB/'event_readiness.csv')
    events = json.loads((OUT/'cash_events.json').read_text())
    observations = pd.read_csv(PUB/'factor_observations.csv').to_dict('records')
    frames = FrozenFrames()
    summaries, outputs = [], {}
    for name in NAMES:
        for bps in [5, 10, 20]:
            account = f'{name}__{bps}bps'
            replay = PhysicalReplay(sessions, scores, name, bps, frames, catalog, events, observations)
            summary, equity, orders, batches, candidates = replay.run()
            summary['account'] = account
            for kind, frame in [('equity', equity), ('orders', orders), ('batches', batches), ('candidates', candidates)]:
                p = OUT/f'{account}__{kind}.csv'
                if p.exists():
                    raise FileExistsError(p)
                frame.to_csv(p, index=False)
                outputs[str(p.relative_to(ROOT))] = sha(p)
            journal = OUT/f'{account}__ledger.json'
            write_new(journal, json_value(dict(journal=replay.ledger.receipts, claims=replay.ledger.claims,
                physical_lots=replay.ledger.physical_lots, tax_lots=replay.ledger.tax_lots,
                tax_disposals=replay.ledger.tax_disposals, last_cash=replay.ledger.cash,
                last_ledger_session=replay.ledger.day, last_session_closed=replay.ledger.closed)))
            outputs[str(journal.relative_to(ROOT))] = sha(journal)
            summaries.append(summary)
            print(json.dumps(summary, ensure_ascii=False), flush=True)
    pd.DataFrame(summaries).to_csv(PUB/'accounts.csv', index=False)
    outputs[str((PUB/'accounts.csv').relative_to(ROOT))] = sha(PUB/'accounts.csv')
    result = dict(name='asr', phase='v35-common-physical-account-replay-cash-stage',
        generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED',
        execution_status='TWELVE_ACCOUNTS_EXECUTED_WITH_EXPLICIT_INTERRUPTS',
        input_readiness_sha256=sha(PUB/'input_readiness.json'),
        implementation_sha256={n: sha(ROOT/n) for n in ['asr_inputs_v35.py', 'physical_replay_v35.py', 'run_asr_physical_v35.py']},
        registered_policy_unchanged=True, model_retrained=False, parameter_search=False,
        historical_results_already_observed=True, new_final_holdout=False,
        physical_quantity_rebasing=False, capital_cny=200000, short_term_cap_fraction=1,
        strategies=list(NAMES), cost_scenarios_bps=[5, 10, 20], sessions=3350, signal_sessions=670,
        quality_retained_instruments=3413, canonical_candidate_events=30414,
        old_observed_events=662, old_associations=2038, pure_cash_adapter_events=len(events),
        all_action_types_supported=False, strict_pit_qualified=False, accounts=summaries,
        new_market_replay_executed=True, new_known_prefix_pnl_computed=True,
        whole_history_net_metrics=None, qualified_win_rate=None, live_trading_approved=False,
        real_broker_reconciliation_status='NOT_PERFORMED_NOT_REQUIRED_FOR_DIAGNOSTIC',
        no_superiority_claim=True, no_factor_improvement_claim=True,
        unsupported_suffix_is_unknown_not_cash=True, network_requests=0,
        output_sha256=outputs, elapsed_seconds=time.monotonic()-started)
    write_new(PUB/'summary.json', result)


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json', dict(error=repr(exc)))
        raise
