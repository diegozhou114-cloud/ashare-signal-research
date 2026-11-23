"""Bind the separate visual diagnostic ledger to all pages of three image PDFs."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
LEDGER = 'research/asr_v66_no_text_diagnostics.json'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def run():
    sealed = [LEDGER, str(Path(__file__).relative_to(ROOT))]
    commits = {}
    for path in sealed:
        commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
        assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
        commits[path] = commit
    ledger = read(LEDGER)
    for key in ['registration', 'source_manifest']:
        assert sha(ledger[key+'_file']) == ledger[key+'_sha256']
    docs = {d['announcement_id']: d for d in (read(m['file']) for m in read(ledger['source_manifest_file']))}
    expected = {'1206164972': 11, '1206264812': 12, '1210613843': 12}
    assert {d['announcement_id']: d['pages'] for d in ledger['documents']} == expected
    visuals = ledger['visual_reviews']
    assert len(visuals) == 35 and {(v['announcement_id'], v['page']) for v in visuals} == {
        (ident, page) for ident, count in expected.items() for page in range(1, count+1)}
    for ident, count in expected.items():
        doc = docs[ident]
        assert sha(doc['source_file']) == doc['source_sha256']
        reader = PdfReader(ROOT/doc['source_file'])
        assert len(reader.pages) == count
        assert all(not (p.extract_text() or '').strip() for p in reader.pages)
    with tempfile.TemporaryDirectory(prefix='asr-v66-no-text-binding-') as temp:
        for v in visuals:
            doc = docs[v['announcement_id']]
            assert v['visually_reviewed'] is True and v['adopted_as_state_evidence'] is False
            assert v['source_file'] == doc['source_file'] and v['source_sha256'] == doc['source_sha256']
            assert sha(v['visual_file']) == v['visual_sha256']
            prefix = str(Path(temp)/f"{v['announcement_id']}-{v['page']}")
            subprocess.run(['pdftoppm', '-f', str(v['page']), '-l', str(v['page']), '-singlefile',
                            '-scale-to', '1500', '-png', str(ROOT/v['source_file']), prefix], check=True, capture_output=True)
            assert hashlib.sha256(Path(prefix+'.png').read_bytes()).hexdigest() == v['visual_sha256']
    assert ledger['adopted_state_claims'] == ledger['original_inventory_changes'] == 0
    assert all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', read(ledger['registration_file'])['preserve_base_commit']], cwd=ROOT, text=True).splitlines())
    assert sha('research/macos_sim_probe.swift') == 'e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b'
    result = dict(status='PASS_DIAGNOSTIC_SOURCE_BINDING_ONLY', input_commits=commits,
                  input_sha256={p: sha(p) for p in sealed}, independently_empty_text_pages=35,
                  independently_rerendered_diagnostic_pages=35, actual_visual_review_records=35,
                  semantic_absence_automatically_proven=False, adopted_state_claims=0,
                  new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
                  qualified_win_rate=None, whole_history_net_metrics=None)
    path = ROOT/'reports_v3/asr_v66/no_text_diagnostic_verification.json'
    with path.open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
