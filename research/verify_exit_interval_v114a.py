"""Independent local issuer-PDF and whole-page review binding for one episode."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from pypdf import PdfReader
import pymupdf

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def check(fact, start, end):
    assert fact['symbol'] == 'sz000700'
    assert fact['start_date'] == '2014-05-09' and fact['end_date'] == '2014-05-27'
    assert fact['start_precision'] == 'OPEN' and fact['end_kind'] == 'RESUMPTION_EXCLUSIVE'
    assert '股票代码：000700' in start[:100] and '股票代码：000700' in end[:100]
    assert '江南模塑科技股份有限公司' in start and '江南模塑科技股份有限公司' in end
    assert '自2014年5月9日（周五）开市起停牌' in start
    assert '公司股票自2014年5月9起连续停牌' in end
    assert '公司股票于2014年5月27日上午开市起复牌' in end
    assert '预计' not in end and '申请' in end
    for key in ('original_signal_pit_available', 'actual_fill_certified', 'previous_session_quote_certified'):
        assert fact[key] is False


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    output = ROOT / spec['output']
    if output.exists(): raise FileExistsError('Never overwrite source audit')
    texts = []
    for proof in spec['documents']:
        meta = read(proof['metadata'])
        assert meta['symbol'] == spec['fact']['symbol'] and meta['announcement_id'] == proof['announcement_id']
        assert meta['source_sha256'] == sha(meta['source_file'])
        assert meta['receipt']['status'] == 200 and meta['receipt']['url'] == meta['url']
        assert proof['visual_reviewed_full_page_this_round'] is True
        assert sha(proof['visual_file']) == proof['visual_sha256']
        reader = PdfReader(ROOT / meta['source_file'])
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text() or ''
        with pymupdf.open(ROOT / meta['source_file']) as pdf:
            mu_text = pdf[0].get_text()
        assert mu_text == read(meta['pages_file'])[0]['text'] == proof['full_original_text']
        assert re.sub(r'\s+', '', text) == re.sub(r'\s+', '', mu_text)
        assert meta['published_date'] == proof['published_date']
        texts.append(re.sub(r'\s+', '', text))
    check(spec['fact'], *texts)
    negatives = []
    for key, value in [('symbol', 'sh600000'), ('start_date', '2014-05-08'),
                       ('end_date', '2014-05-28'), ('end_kind', 'CONFIRMED_THROUGH_INCLUSIVE'),
                       ('start_precision', 'DATE_ONLY'), ('previous_session_quote_certified', True),
                       ('actual_fill_certified', True)]:
        fact = deepcopy(spec['fact']); fact[key] = value
        try: check(fact, *texts)
        except AssertionError: negatives.append(key)
        else: raise AssertionError('Invalid source control accepted')
    output.parent.mkdir(parents=True, exist_ok=False)
    with output.open('x') as out:
        json.dump(dict(status='PASS_V114A_OPEN_START_AND_EXCLUSIVE_RESUMPTION_ORIGINAL_PDFS',
            verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
            auditor_sha256=sha('research/verify_exit_interval_v114a.py'), fact=spec['fact'],
            original_pdf_pages_reparsed=2, full_page_visual_reviews=2,
            negative_controls_passed=negatives, new_http_requests=0, account_replays=0,
            previous_session_requirement_waived=False, original_metadata_and_reviews_unchanged=True,
            qualified_win_rate=None, model_promoted=False), out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
    print(output.relative_to(ROOT))


if __name__ == '__main__': run(sys.argv[1])
