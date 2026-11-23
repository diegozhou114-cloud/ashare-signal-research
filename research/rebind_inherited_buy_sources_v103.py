"""Rebind all inherited opening candidates to primary bytes; no economic replay."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

import pymupdf

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact(text):
    return ''.join(text.split())


def dated(text, day):
    return tuple(map(int, day.split('-'))) in [tuple(map(int, t)) for t in
        re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', text)]


def proof_bytes(item, symbol):
    p, visual = item['original'], item['visual_review']
    assert p['visually_reviewed'] is visual['visually_reviewed'] is True
    assert p['visual_file'] == visual['visual_file'] and p['visual_sha256'] == visual['visual_sha256']
    assert sha(visual['source_file']) == visual['source_sha256']
    assert sha(visual['visual_file']) == visual['visual_sha256']
    catalog = read(item['catalog_file'])
    assert catalog['directory_complete'] and catalog['symbol'] == symbol
    raw_rows = []
    for page in item['raw_directory_pages']:
        assert sha(page['file']) == page['sha256']
        raw = read(page['file'])
        assert raw['totalAnnouncement'] == catalog['total']
        raw_rows.extend(raw['announcements'])
    assert len(raw_rows) == catalog['total']
    originals = [r for r in raw_rows if r['announcementId'] == p['announcement_id']]
    assert originals and all(r == originals[0] for r in originals)
    original = originals[0]
    day = datetime.fromtimestamp(original['announcementTime'] / 1000, ZoneInfo('Asia/Shanghai')).date().isoformat()
    assert original['secCode'] == symbol[2:] and day == p['published_date']
    assert 'https://static.cninfo.com.cn/' + original['adjunctUrl'] == p['source_url']
    assert item['catalog_row'] in catalog['rows']
    assert item['catalog_row']['announcement_id'] == p['announcement_id']
    assert item['catalog_row']['published_date'] == day and item['catalog_row']['url'] == p['source_url']
    with pymupdf.open(ROOT / visual['source_file']) as doc:
        header = compact(doc[0].get_text())[:350]
        assert re.search(r'(?:证券|股票)代码[：:；;]*' + symbol[2:], header)
        text = compact(doc[p['page'] - 1].get_text())
    quote = compact(p['quote'])
    assert quote and quote in text
    begin = text.index(quote)
    return dict(announcement_id=p['announcement_id'], page=p['page'], quote=quote,
        start=begin, end=begin + len(quote), compact_page_sha256=hashlib.sha256(text.encode()).hexdigest(),
        source_file=visual['source_file'], source_sha256=visual['source_sha256'],
        visual_file=visual['visual_file'], visual_sha256=visual['visual_sha256'],
        published_date=day, url=p['source_url'], catalog_file=item['catalog_file'])


def bound(row, proofs):
    claim, target = row['legacy_claim'], row['target_date']
    start, end = claim['start_date'], claim['end_date']
    assert claim['reviewed_as_affirmative_issuer_state'] is True and start <= target <= end
    begin, finish = proofs['start_evidence']['quote'], proofs['end_evidence']['quote']
    assert dated(begin, start) and '停牌' in begin
    assert not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若', begin)
    if target == start:
        assert '开市起停牌' in begin
        return 'LITERAL_FIRST_OPEN_ONLY'
    assert start < target < end and claim['end_kind'] == 'RESUMPTION_EXCLUSIVE'
    # One issuer document must explicitly recall the interruption and affirm the later resumption.
    assert proofs['start_evidence']['source_file'] == proofs['end_evidence']['source_file']
    assert dated(finish, end) and not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若', finish)
    y, m, d = map(int, end.split('-'))
    assert re.search(fr'{y}年{m}月{d}日[^。；;]{{0,30}}(?:复牌|恢复交易)', finish)
    return 'STRICT_INTERIOR_SAME_ISSUER_DOCUMENT'


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    plan = read(spec['plan'])
    for p, h in plan['source_files_sha256'].items():
        assert sha(p) == h, p
    assert len(plan['source_plan']) == 37
    assert len({(r['symbol'], r['target_date']) for r in plan['source_plan']}) == 28
    public = ROOT / spec['output']
    if public.exists():
        raise FileExistsError('Never overwrite a source binding attempt')
    rows = []
    for row in plan['source_plan']:
        record = dict(symbol=row['symbol'], target_date=row['target_date'], claim_id=row['claim_id'])
        try:
            proofs = {role: proof_bytes(p, row['symbol']) for role, p in row['proofs'].items()}
            basis = bound(row, proofs)
            record.update(status='PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT', bound_basis=basis, proofs=proofs,
                inherited_visual_reviews_reused=True, new_visual_reviews=0,
                original_signal_pit_available=row['legacy_claim']['original_signal_pit_available'])
        except (AssertionError, KeyError, ValueError) as exc:
            record.update(status='SOURCE_OR_BOUND_REJECTED_KEEP_UNKNOWN', error_type=type(exc).__name__, error=str(exc))
        rows.append(record)
    groups = {}
    for row in rows:
        if row['status'] == 'PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT':
            groups.setdefault((row['symbol'], row['target_date']), []).append(row)
    facts = [dict(fact_id='v103_' + symbol + '_' + day, symbol=symbol, exact_opening_date=day,
                  supporting_claim_ids=sorted(r['claim_id'] for r in records),
                  retrospective_only=True, independent_source_audit_required=True,
                  original_signal_or_economics_changed=False)
             for (symbol, day), records in sorted(groups.items(), key=lambda item: (item[0][1], item[0][0]))]
    public.mkdir(parents=True)
    write(public / 'claim_source_bindings.json', rows)
    write(public / 'opening_fact_candidates.json', facts)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), candidate_claim_associations=37, candidate_date_symbols=28,
        source_state_counts=dict(Counter(r['status'] for r in rows)),
        bound_basis_counts=dict(Counter(r['bound_basis'] for r in rows if 'bound_basis' in r)),
        opening_fact_candidates=len(facts), inherited_visual_reviews_reused=True, new_visual_reviews=0,
        independent_source_audit_required=True, new_http_requests=0, new_classifications=0,
        new_fills=0, new_model_fits=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, output_sha256={str(p.relative_to(ROOT)): sha(str(p.relative_to(ROOT)))
                                             for p in public.iterdir() if p.is_file()})
    write(public / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


if __name__ == '__main__':
    run(sys.argv[1])
