"""Audit all saved WAF responses and their chronology; no new requests or scores."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    capture_path=ROOT/'reports_v3/asr_v53/tencent_forward/2026-11-13/capture.json'
    capture=json.loads(capture_path.read_text())
    responses=[]
    for name,digest in capture['evidence_sha256'].items():
        if not name.endswith('/receipts.json'):continue
        assert sha(ROOT/name)==digest,name
        for row in json.loads((ROOT/name).read_text()):
            if row.get('status')==501:
                path=ROOT/row['file'];assert sha(path)==row['sha256'],row['file']
                assert b'waf.tencent.com/501page.html' in path.read_bytes(),row['file']
                responses.append(row)
    responses.sort(key=lambda r:r['started_at'])
    assert len(responses)==3435
    def cited(row):return {k:row[k] for k in ['file','sha256','started_at','status','url']}
    result=dict(phase='v54-saved-response-failure-cause-audit',status='PASS_WAF_RESPONSE_IDENTIFIED',
        generated_at=datetime.now(timezone.utc).isoformat(),new_http_requests=0,checked_waf_responses=len(responses),
        source_capture_sha256=sha(capture_path),source_capture=str(capture_path.relative_to(ROOT)),
        blocked_hosts=['web.ifzq.gtimg.cn'],first=cited(responses[0]),last=cited(responses[-1]),
        finding='All3435 saved501 responses contain Tencent WAF validation-page redirects. This proves access restriction, not a missing Shenzhen market or a specific rate-limit cause.',
        ordering_bias='v53 requested SH first, then SZ; all SZ requests occurred in the later blocked segment. The complete requested pool remains3052 and source failures remain explicit.',
        source_repair_rules=['Do not retry the known blocked host during the v54 run, change identity/IP, solve the challenge or rotate hosts to bypass it.',
            'Recognize validation responses and stop the host for a run; no queued same-host requests after block recognition.',
            'Interleave sorted SH/SZ identities deterministically before any scoring to avoid placing an entire exchange last.',
            'Probe the independent Baostock source update clock before full collection; stale benchmark/pilots stop full work and scoring.'],
        qualified_win_rate=None,new_market_replay=False,model_retrained=False)
    pub=ROOT/'reports_v3/asr_v54';pub.mkdir(parents=True,exist_ok=True)
    with (pub/'failure_audit.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
