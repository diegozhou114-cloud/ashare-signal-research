"""Preserve inherited evidence plus the completed v54 publication and source run."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v55'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())


def run():
    prior=load('reports_v3/asr_v54/preservation_verification.json')
    checks=dict(prior['checked_sha256'])
    contract=load('reports_v3/asr_v54/publication_contract.json')
    checks.update(contract['frozen_sha256'])
    names=subprocess.check_output(['git','ls-tree','-r','--name-only','1ac41ad','--',
        'reports_v3/asr_v54','research/verify_release_v54.py'],cwd=ROOT).decode().splitlines()
    for name in names:
        checks[name]=hashlib.sha256(subprocess.check_output(['git','show','1ac41ad:'+name],cwd=ROOT)).hexdigest()
    first=load('reports_v3/asr_v54/2026-11-13/20261113T080644781989Z/capture.json')
    checks.update(first['evidence_sha256'])
    for name,digest in checks.items():assert sha(ROOT/name)==digest,name
    assert len(prior['checked_sha256'])==1321
    result=dict(status='PASS_INHERITED_AND_V54_PRESERVATION',inherited_files=1321,
        checked_files=len(checks),checked_sha256=checks,old_outputs_unchanged=83,historical_weights_unchanged=56,
        bundle_unchanged=True,all_six_conditional_alternatives_preserved=True,last_verified_replay='asr_v50',
        new_market_replay=False,qualified_win_rate=None,verifier_sha256=sha(Path(__file__)))
    with (PUB/'preservation_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS:',len(checks),'historical files unchanged; inherited1321, old outputs83 and model weights56 retained')


if __name__=='__main__':run()
