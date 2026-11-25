"""Resume a transiently interrupted CNINFO archive from an audited document prefix."""
import sys

from asr_eastmoney_pairs_v78 import utcnow
from asr_gap_sources_v60 import PilotHTTP
from asr_signal_audit_v87 import committed
from audit_market_notice_record_dates import verified_notices
from collect_public_distribution_notices import implementation
from run_cash_conservation_v139 import ROOT, read, sha, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    prior_protocol = spec['collection_protocol']
    original = read(prior_protocol)
    prior = read(spec['previous'])
    assert prior['protocol_sha256'] == sha(prior_protocol)
    rows, documents = verified_notices(prior, original, allow_partial=True)
    assert prior['failure']['error_type'] in ('ConnectionError', 'ReadTimeout', 'ConnectTimeout')
    selected = [row for row in rows if implementation(row)]
    pending = selected[len(documents):]
    assert pending and len(selected) <= original['maximum_documents']
    offset = len(prior['pages']) + len(documents)
    failed = read(spec['failure_receipt'])
    assert (failed['index'], failed['method'], failed['url']) == (offset, 'GET', pending[0]['url'])
    assert failed['error'].startswith(prior['failure']['error_type'] + ':')
    assert 'ACCESS_RESTRICTED' not in failed['error']
    raw = ROOT / spec['data_directory'] / 'http'
    raw.mkdir(parents=True, exist_ok=False)
    http = PilotHTTP(raw, offset + len(pending))
    http.calls = offset
    failure = None
    try:
        for row in pending:
            body, receipt = http.request('GET', row['url'])
            if not body.startswith(b'%PDF'):
                raise ValueError('Expected issuer PDF')
            documents.append(dict(row, response=receipt))
            if len(documents) % 50 == 0:
                print(len(documents), '/', len(selected), 'documents', flush=True)
    except (OSError, ValueError, KeyError, TypeError) as error:
        failure = dict(error_type=type(error).__name__, error=str(error))
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    write(report, dict(status='COMPLETE_PUBLIC_NOTICE_SCOPE' if failure is None else 'PARTIAL_PUBLIC_NOTICE_SCOPE',
        protocol_sha256=sha(prior_protocol), resume_protocol_sha256=sha(protocol), checked_at=utcnow(),
        rows=rows, pages=prior['pages'], documents=documents, requests=http.calls, failure=failure,
        reused_documents=offset-len(prior['pages']), total_requests_including_failed=http.calls+1,
        archived_failure_receipt=spec['failure_receipt']))
    print(report, len(documents), failure, flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
