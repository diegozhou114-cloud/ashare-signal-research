"""Offline replay of retained context bytes and the single new Sina format probe."""
from datetime import datetime, timezone
import json
from unittest.mock import patch

import pandas as pd

import asr_context_audit_v88 as context


def run():
    registry=context.registry()
    with patch('requests.sessions.Session.request',side_effect=AssertionError('Offline verification; no network')):
        spec,summary,universe,benchmark,clocks,selected,calls=context.reconstruct(registry['offline_context_protocol'])
        public=context.evidence.path(spec['report_directory'])
        old=context.evidence.read(public / 'context_audit.json')
        context.evidence.require(universe==context.evidence.read(public / 'current_universe.json'),'Old universe changed')
        context.evidence.require(selected=='benchmark_eastmoney' and clocks==old['clocks'],'Old context receipt changed')
        probe=context.evidence.read(registry['sina_probe_summary'])
        context.evidence.require(probe['ok'] and probe['diagnostic_only'] and probe['new_http_requests']==1
            and not probe['real_context_accepted'],'Probe scope changed')
        for path,digest in probe['evidence_sha256'].items():
            context.evidence.require(context.evidence.sha(path)==digest,'Changed probe evidence')
        first=context.evidence.path(registry['sina_probe_http'])
        request=context.evidence.read(first / 'request.json');receipt=context.evidence.read(first / 'receipt.json')
        context.evidence.require(receipt['ok'] and receipt['http_status']==200 and receipt['retries']==receipt['redirects_followed']==0
            and context.evidence.sha(first / 'response.bin')==receipt['response_sha256'],'Probe HTTP not verified')
        backup=context.benchmark_from_bytes(request,(first / 'response.bin').read_bytes(),'benchmark_sina',spec['day'])
        context.evidence.require(backup.date.tolist()==benchmark.date.tolist(),'Backup historical session prefix differs')
        for column in ('open','close','high','low'):
            context.evidence.require(backup[column].notna().all(),'Missing backup prices')
    tests=context.evidence.path(registry['test_log']).read_text()
    context.evidence.require('Ran 10 tests' in tests and tests.rstrip().endswith('OK'),'Missing passing new test receipt')
    result=dict(status='PASS_V88_OFFLINE_CONTEXT_RECONSTRUCTION_AND_DUAL_BENCHMARK_PARSER',
        generated_at=datetime.now(timezone.utc).isoformat(),registry=context.REGISTRY,registry_sha256=context.evidence.sha(context.REGISTRY),
        old_context_day=spec['day'],old_context_http_requests=calls,old_exchange_rows=len(universe),
        old_eligible_rows=sum(r['reason'] is None for r in universe),old_universe_exact=True,
        archived_primary_benchmark_rows=len(benchmark),new_probe_benchmark_rows_through_old_day=len(backup),
        benchmark_observed_session_prefix_exact=True,sina_probe_new_http_requests=1,
        live_automatic_fallback_exercised=False,synthetic_primary_deadline_backup_and_legacy_reader_test_passed=True,
        new_tests_passed=10,new_real_contexts_accepted=0,new_signal_days=0,new_performance_samples=0,
        verifier_new_http_requests=0,new_training_runs=0,new_account_replays=0,model_promoted=False,
        historical_st_complete=False,historical_pit_complete=False,qualified_win_rate=None,whole_history_net_metrics=None)
    target=context.evidence.path(registry['offline_output'])
    with target.open('x') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
