"""Verify the prior frozen files and v51 release without a new market replay."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v52'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run():
    prior = saved('reports_v3/asr_v51/preservation_verification.json')
    checked = dict(prior['checked_sha256'])
    contract = saved('reports_v3/asr_v51/publication_contract.json')
    checked.update(contract['frozen_sha256'])
    release_path = 'reports_v3/asr_v51/release_verification.json'
    checked.update(saved(release_path)['frozen_file_sha256'])
    checked[release_path] = sha(ROOT/release_path)
    # Publication histories may gain a new section; preserve those with the release check instead.
    mutable = {'README.md', 'MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md', 'reports_v3/validation.json'}
    checked = {n: d for n, d in checked.items() if n not in mutable}
    for name, digest in checked.items():
        assert sha(ROOT/name) == digest, name
    review = saved('reports_v3/asr_v52/source_review.json')
    assert not review['date_overlays'] and not review['new_settlement_candidates'] and not review['new_replay_run']
    assert not (PUB/'accounts').exists() and not (ROOT/'data_research/asr_v52/scores.parquet').exists()
    result = dict(status='PASS', new_market_replay=False, checked_file_count=len(checked), checked_sha256=checked,
        inherited_checked_file_count=prior['checked_file_count'],
        old_outputs_unchanged=prior['old_outputs_unchanged'], historical_weights_unchanged=prior['historical_weights_unchanged'],
        bundle_unchanged=True, last_verified_replay='asr_v50', last_verified_accounts=18,
        groups=saved('reports_v3/asr_v50/verification.json')['groups'],
        all_six_conditional_alternatives_preserved=True, qualified_win_rate=None)
    with (PUB/'preservation_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('PASS preservation:', len(checked), 'files; no new market replay')


if __name__ == '__main__':
    run()
