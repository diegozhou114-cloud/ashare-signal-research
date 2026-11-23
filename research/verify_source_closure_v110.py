"""Check all inherited freezes and new evidence, excluding the running cohort."""
from datetime import datetime, timezone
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
    output = ROOT / 'reports_v3/asr_v110/closure_verification.json'
    if output.exists():
        raise FileExistsError('Never overwrite closure verification')
    parent_path = 'data_research/asr_v64/continuation_v104a_bulk_buy_evidence_live_capture_20261118.json'
    parent = read(parent_path)
    maps, inputs = {}, {}
    for key in ('artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256'):
        for path, digest in parent[key].items():
            assert sha(path) == digest, path
        maps[key] = len(parent[key])
    names = ['research/asr_v105_no_sale_inventory.json', 'research/asr_v106_source_binding.json',
             'research/asr_v106_source_audit.json', 'research/asr_v107_exact_no_sale.json',
             'research/asr_v107_exact_no_sale_audit.json', 'research/asr_v108_primary_rights_packet.json',
             'research/asr_v109_closed_capital_components.json', 'research/asr_v109_capital_audit.json',
             'research/asr_v110_historical_gap_pilot.json', 'research/asr_v110_historical_gap_audit.json']
    for name in names:
        for path, digest in read(name)['frozen_sha256'].items():
            assert sha(path) == digest, path
            inputs[path] = digest
    for path, digest in read('research/asr_v106_source_plan.json')['source_files_sha256'].items():
        assert sha(path) == digest, path
        inputs[path] = digest
    checked_maps = 0
    artifacts = {}
    for version in ('v105', 'v106', 'v107', 'v108', 'v109', 'v110'):
        for base in ('reports_v3/asr_' + version, 'data_research/asr_' + version):
            for path in (ROOT / base).rglob('*'):
                if not path.is_file():
                    continue
                relative = str(path.relative_to(ROOT))
                artifacts[relative] = sha(relative)
                body = read(relative) if path.suffix == '.json' else None
                if not isinstance(body, dict):
                    continue
                for key in ('output_sha256', 'evidence_sha256'):
                    for name, digest in body.get(key, {}).items():
                        target = name if name.startswith(('research/', 'reports_v3/', 'data_research/')) else str((path.parent / name).relative_to(ROOT))
                        assert sha(target) == digest, target
                        checked_maps += 1
    economic = read('reports_v3/asr_v107/exact_opening_no_sale_20261118/verification.json')
    assert economic['totals'] == dict(cases=6030, mature=6021, reclassified_unknown_inputs=54,
        original_resolved_preserved=4350, resolved=4356, unresolved_mature=1665, newly_resolved=6, immature=9)
    capital = read('reports_v3/asr_v109/closed_capital_components_20261118/source_verification.json')
    assert capital['verified_derived_zero_components'] == 5 and len(capital['negative_controls_passed']) == 7
    historical = read('reports_v3/asr_v110/historical_gap_pilot_20261118/source_verification.json')
    assert historical['independently_reparsed_http_responses'] == 21
    assert all(c['both_sources_lack_target'] and c['status_still_unknown'] for c in historical['checks'])
    changes = subprocess.check_output(['git', 'diff', '--name-status', BASE], cwd=ROOT, text=True).splitlines()
    assert changes and all(line.startswith('A\t') for line in changes)
    unrelated = 'research/macos_sim_probe.swift'
    assert sha(unrelated) == parent['unrelated_swift_sha256']
    assert subprocess.run(['git', 'ls-files', '--error-unmatch', unrelated], cwd=ROOT, capture_output=True).returncode != 0
    result = dict(status='PASS_INHERITED_FREEZES_NEW_SOURCE_AND_ECONOMIC_AUDITS_ADDITIONS_ONLY',
        verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha('research/verify_source_closure_v110.py'),
        parent_continuation=parent_path, parent_continuation_sha256=sha(parent_path),
        parent_maps_verified=maps, unique_new_protocol_source_inputs=len(inputs),
        nested_output_hashes_verified=checked_maps, artifact_sha256=artifacts,
        source_binding_input_sha256=inputs, baseline=BASE, tracked_additions=len(changes),
        tracked_diff_all_additions=True, unrelated_swift_sha256=sha(unrelated),
        live_collection_files_excluded=True, no_jev=True, no_subagents=True, no_git_push=True,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    with output.open('x') as out:
        json.dump(result, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
    print(json.dumps({k: v for k, v in result.items() if k not in ('artifact_sha256', 'source_binding_input_sha256')}, ensure_ascii=False))


if __name__ == '__main__':
    run()
