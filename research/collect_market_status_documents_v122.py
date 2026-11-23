"""Download a fixed primary-document packet through the frozen bounded worker."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.collect_previous_session_documents_v100 import sha, write


def collect(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / name) == digest, name
    assert len(spec['documents']) == spec['max_http_requests'] == 3
    data, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if data.exists() or public.exists():
        raise FileExistsError('Never overwrite a source attempt')
    data.mkdir(parents=True); public.mkdir(parents=True)
    rows = []
    for index, document in enumerate(spec['documents']):
        row = dict(document=document, attempts=1)
        try:
            result = subprocess.run([sys.executable, str(ROOT / 'research/collect_previous_session_documents_v100.py'),
                'worker', protocol, str(index)], cwd=ROOT, capture_output=True, text=True,
                timeout=spec['process_deadline_seconds'])
            row.update(returncode=result.returncode, stderr=result.stderr, stdout=result.stdout)
            row['ok'] = result.returncode == 0
            if row['ok']:
                row['response'] = json.loads(result.stdout)
        except subprocess.TimeoutExpired:
            row.update(ok=False, error='PROCESS_HARD_TIMEOUT_CHILD_KILLED_AND_REAPED')
        rows.append(row)
        write(data / (document['announcement_id'] + '_attempt.json'), row)
        if not row['ok']:
            break
    report = dict(phase='v122-fixed-primary-status-document-packet', collected_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(ROOT / protocol), results=rows, attempted_http_requests=len(rows),
        complete=len(rows) == 3 and all(r['ok'] for r in rows), retries=0, redirects_followed=0,
        titles_are_not_proof=True, new_model_fits=0, new_replays=0, qualified_win_rate=None)
    write(public / 'collection.json', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    collect(sys.argv[1])
