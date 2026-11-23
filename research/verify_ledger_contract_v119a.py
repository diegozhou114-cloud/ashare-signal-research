"""Check the two frozen extraction functions; retain the prior three passing tests."""
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path,digest in spec['frozen_sha256'].items(): assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest,path
    result = json.loads((ROOT / spec['prior_tests']).read_text())
    assert result['tests_run'] == 4 and result['failures'] == 1 and result['errors'] == 0
    names = ('new_actual_coefficients_conserve_cash_shares_and_short_tax',
             'new_events_keep_partial_sale_rebuy_and_short_domain_guards',
             'prior_terms_preserved_and_changed_source_payloads_rejected')
    assert all('test_' + n + ' (test_derived_rights_v119.CompleteRightsTests.test_' + n + ') ... ok' in result['output'] for n in names)
    assert 'test_frozen_execution_and_extraction_differ_only_in_ledger_import' in result['output']
    def selected(path):
        return {n.name:ast.dump(n) for n in ast.parse((ROOT / path).read_text()).body
                if isinstance(n,ast.FunctionDef) and n.name in ('execute','no_trade_fact')}
    assert selected('deferred_sleeve_v119.py') == selected('asr_deferred_sleeves_v95a.py')
    assert len(selected('deferred_sleeve_v119.py')) == 2
    assert (ROOT / 'physical_replay_v119.py').read_text() == (ROOT / 'physical_replay_v113.py').read_text().replace('from derived_rights_settlement_v113 import','from derived_rights_settlement_v119 import')
    report = dict(status='PASS_V119A_THREE_SEALED_LEDGER_TESTS_AND_EXACT_EXECUTION_CONTRACT',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=hashlib.sha256((ROOT / protocol).read_bytes()).hexdigest(),
        auditor_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),prior_report_sha256=spec['frozen_sha256'][spec['prior_tests']],
        retained_passing_tests=list(names),new_ast_checks=['execute','no_trade_fact'],physical_executor_import_only=True,
        correction='The failed v119 test compared every v95a module function, including unrelated prefix/main helpers. Contract applies only to execute and no_trade_fact, as previously registered. No executor or ledger changed; no prior tests rerun.',
        new_market_replays=0,new_http_requests=0)
    with (ROOT / spec['output']).open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2);stream.write('\n')
    print(report)


if __name__ == '__main__': run(sys.argv[1])
