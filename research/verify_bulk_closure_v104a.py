"""Seal preservation evidence without hashing any live collection output."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BASE = 'ab5429b6678a50c6f9c933a37ec97bc33d2bfa42'


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def run():
    output = ROOT / 'reports_v3/asr_v104a/closure_verification.json'
    assert not output.exists()
    parent_name = 'data_research/asr_v64/continuation_v101_entry_pause_and_live_capture_20261118.json'
    parent = read(parent_name)
    verified = {}
    for field in ['artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256']:
        for p, h in parent[field].items():
            assert sha(p) == h, p
        verified[field] = len(parent[field])
    inputs = {}
    for name in ['research/asr_v102_buy_source_inventory.json', 'research/asr_v103_source_binding.json',
                 'research/asr_v103a_source_binding.json', 'research/asr_v103a_source_audit.json',
                 'research/asr_v104a_bulk_entry.json', 'research/asr_v104a_bulk_entry_audit.json']:
        spec = read(name)
        for p, h in spec['frozen_sha256'].items():
            assert sha(p) == h, p
            inputs[p] = h
    for p, h in read('research/asr_v103_source_plan.json')['source_files_sha256'].items():
        assert sha(p) == h, p
        inputs[p] = h
    for base in ['reports_v3/asr_v103', 'reports_v3/asr_v103a', 'reports_v3/asr_v104a']:
        for path in (ROOT / base).rglob('*'):
            if not path.is_file():
                continue
            body = json.loads(path.read_text()) if path.suffix == '.json' else {}
            if not isinstance(body, dict):
                continue
            for p, h in body.get('output_sha256', {}).items():
                target = str((path.parent / p).relative_to(ROOT)) if not p.startswith(('research/', 'data_research/', 'reports_v3/')) else p
                assert sha(target) == h, target
    failure = read('reports_v3/asr_v104/bulk_entry_no_fill_20261118/failure.json')
    assert failure['exit_code'] == 1 and failure['partial_case_records'] == 6021
    with gzip.open(ROOT / 'data_research/asr_v104/bulk_entry_no_fill_20261118/classifications.jsonl.gz', 'rt') as stream:
        assert sum(1 for _ in stream) == 6021
    audit = read('reports_v3/asr_v104a/bulk_entry_no_fill_20261118/verification.json')
    assert audit['totals']['cases'] == 6030 and audit['totals']['original_resolved_preserved'] == 4290
    assert audit['totals']['newly_resolved'] == 60 and audit['totals']['resolved'] == 4350
    changed = subprocess.check_output(['git', 'diff', '--name-status', BASE], cwd=ROOT, text=True).splitlines()
    assert changed and all(line.startswith('A\t') for line in changed)
    unrelated = 'research/macos_sim_probe.swift'
    assert sha(unrelated) == parent['unrelated_swift_sha256']
    assert subprocess.run(['git', 'ls-files', '--error-unmatch', unrelated], cwd=ROOT, capture_output=True).returncode != 0
    receipt = dict(status='PASS_PARENT_ALL_FROZEN_INPUTS_FAILED_ATTEMPT_AND_ADDITIONS_ONLY',
        verified_at=datetime.now(timezone.utc).isoformat(), parent_continuation=parent_name,
        parent_continuation_sha256=sha(parent_name), parent_maps_verified=verified,
        unique_frozen_protocol_and_primary_source_files=len(inputs), tracked_diff_all_additions=True,
        tracked_additions=len(changed), baseline=BASE, unrelated_swift_sha256=sha(unrelated),
        live_collection_files_excluded=True, no_jev=True, no_subagents=True, no_git_push=True,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    with output.open('x') as out:
        json.dump(receipt, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == '__main__':
    run()
