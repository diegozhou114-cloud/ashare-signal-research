"""Record completed v132 full-page review; certify dates only after audit."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from record_review_v126 import compact_pages, fragments, UNVERIFIED

ROOT = Path(__file__).resolve().parents[1]
DATES = {
    '1203566518': ('2017-06-01', '2017-06-02'),
    '1203603202': ('2017-06-14', '2017-06-15'),
    '1203615436': ('2017-06-20', '2017-06-21'),
    '1203653744': ('2017-07-05', '2017-07-06'),
    '1203689201': ('2017-07-13', '2017-07-14'),
    '1204535005': ('2018-04-03', '2018-04-04'),
    '1204790074': ('2018-05-03', '2018-05-04'),
    '1204926967': ('2018-05-16', '2018-05-17'),
    '1204982127': ('2018-05-28', '2018-05-29'),
    '1204982730': ('2018-05-29', '2018-05-30'),
    '1204982636': ('2018-05-29', '2018-05-30'),
    '1205017463': ('2018-06-06', '2018-06-07'),
    '1205033567': ('2018-06-08', '2018-06-11'),
    '1205037669': ('2018-06-12', '2018-06-13'),
    '1205066563': ('2018-06-26', '2018-06-27'),
    '1205123120': ('2018-07-11', '2018-07-12'),
    '1205183915': ('2018-07-23', '2018-07-24'),
    '1205169424': ('2018-07-23', '2018-07-24'),
    '1205265441': ('2018-08-14', '2018-08-15'),
    '1205273581': ('2018-08-16', '2018-08-17'),
    '1205333703': ('2018-08-30', '2018-08-31'),
    '1205513446': ('2018-10-25', '2018-10-26'),
    '1205840404': ('2019-02-22', '2019-02-25'),
    '1205966440': ('2019-04-08', '2019-04-09'),
    '1206017320': ('2019-04-18', '2019-04-19'),
    '1206051882': ('2019-04-24', '2019-04-25'),
    '1206277303': ('2019-05-23', '2019-05-24'),
    '1206347737': ('2019-06-17', '2019-06-18'),
    '1206365161': ('2019-06-25', '2019-06-26'),
    '1206415320': ('2019-07-09', '2019-07-10'),
    '1206471397': ('2019-07-30', '2019-07-31'),
    '1207524167': ('2020-04-24', '2020-04-27'),
    '1207844356': ('2020-05-28', '2020-05-29'),
    '1207906202': ('2020-06-15', '2020-06-16'),
    '1207915437': ('2020-06-17', '2020-06-18'),
    '1207931025': ('2020-06-24', '2020-06-29'),
    '1208002176': ('2020-07-09', '2020-07-10'),
    '1208036376': ('2020-07-21', '2020-07-22'),
    '1209323846': ('2021-03-08', '2021-03-09'),
    '1209789377': ('2021-04-29', '2021-04-30'),
}
NOTES = {
    '1204926967': 'Ex May17 and listing May18 are distinct; no account-credit certification.',
    '1204982730': 'Ex May30 and listing May31 are distinct; no account-credit certification.',
    '1205966440': 'Application paragraph prints 2018-03-29; not the named 2019-04-08 record date.',
    '1206347737': 'Adjusted cash/transfer per10 is 5.001187, not proposal5; full terms not certified.',
    '1206350392': '113011/191011 bond conversion interruption is not a stock suspension or a record date.',
    '1208002176': 'Ex Jul10 and listing Jul13 differ. Tax correction1208019389 does not alter implementation dates.',
    '1208019389': 'Corrects Stock Connect net cash0.90 to0.45; not a new event or a date revision.',
    '1208036376': 'A/H, not A/B: named A-share dates only; H-share distribution is another announcement.',
}


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def date_quotes(texts, field, value, is_shanghai):
    flat, loc = compact_pages(texts)
    if is_shanghai:
        day = r'\d{4}/\d{1,2}/\d{1,2}'
        pattern = (r'股份类别股权登记日最后交易日?除权（息）日'
            r'(?:新增无限售条件流通股份上市日)?现金红利发放日Ａ股' + day + '－' + day + r'(?:' + day + r'){1,2}')
    else:
        label = r'(?:A股)?股权登记日' if field == 'record_date' else r'(?:A股)?除权除息日'
        year, month, day = map(int, value.split('-'))
        pattern = label + rf'(?:为)?[:：]?{year}年0?{month}月0?{day}日'
    matches = list(re.finditer(pattern, flat))
    assert matches, (field, value)
    # Preserve following source characters so a terminal day cannot be truncated.
    return [dict(fragments=fragments(texts, loc[m.start():m.end()+8])) for m in matches]


def run(protocol):
    spec = json.loads((ROOT / protocol).read_bytes())
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    manifest = json.loads((ROOT / spec['page_manifest']).read_bytes())
    out = ROOT / spec['output_directory']
    out.mkdir(parents=True, exist_ok=False)
    documents, reviewed = [], []
    for entry in manifest['documents']:
        meta = entry['document']; aid = meta['announcement_id']
        texts = [(ROOT / p['text_file']).read_bytes().decode('utf-8') for p in entry['pages']]
        role = ('CONTEXT_ONLY_BOND_CONVERSION_NOTICE' if aid == '1206350392' else
            'SAME_EVENT_TAX_CORRECTION_NOT_DATE_REVISION' if aid == '1208019389' else 'PRIMARY_IMPLEMENTATION')
        fact = dict(meta, market_scope='A_SHARE', **dict.fromkeys(UNVERIFIED, False))
        fact.update(source_role=role, adopted_for_event=role == 'PRIMARY_IMPLEMENTATION',
            record_date_primary_verified=False, ex_date_primary_verified=False, contextual_date_quotes={})
        if aid in DATES:
            fact.update(zip(('record_date', 'ex_date'), DATES[aid]))
            fact['contextual_date_quotes'] = {f:date_quotes(texts, f, fact[f], meta['symbol'].startswith('sh'))
                for f in ('record_date', 'ex_date')}
            fact.update(event_key=meta['symbol'] + ':' + fact['ex_date'],
                record_date_primary_verified=True, ex_date_primary_verified=True)
        else:
            fact['context_quotes'] = [dict(page=i, start=0, end=len(t), quote=t) for i,t in enumerate(texts, 1)]
            fact['associated_primary_announcement_id'] = '1206365161' if aid == '1206350392' else '1208002176'
        if aid in NOTES:
            fact['note'] = NOTES[aid]
        documents.append(fact)
        reviewed.append(dict(announcement_id=aid, source_file=meta['source_file'], source_sha256=meta['source_sha256'],
            pages=[dict(p, visually_reviewed=True) for p in entry['pages']], reading_sheets=entry['reading_sheets']))
    events = [{k:d[k] for k in ('event_key', 'symbol', 'record_date', 'ex_date')} |
        dict(primary_announcement_id=d['announcement_id'], confirmation_announcement_ids=[],
            associated_context_announcement_ids=[x['announcement_id'] for x in documents
                if x.get('associated_primary_announcement_id') == d['announcement_id']],
            record_date_primary_verified=True, ex_date_primary_verified=True, complete_terms_verified=False)
        for d in documents if d['adopted_for_event']]
    assert len(events) == spec['expected_events'] == 40
    stamp = datetime.now(timezone.utc).isoformat()
    facts = dict(status='V134_REVIEWED_DATES_PENDING_INDEPENDENT_AUDIT', reviewed_at=stamp,
        protocol_sha256=sha(protocol), documents=documents, events=sorted(events, key=lambda e:e['event_key']),
        new_http_requests=0, new_account_replays=0, new_model_fits=0, qualified_win_rate=None)
    receipt = dict(reviewed_at=stamp, reviewer='Codex full-page text and actual visual review; not external review',
        page_manifest_sha256=sha(spec['page_manifest']), reviewed_documents=len(reviewed),
        reviewed_pages=sum(len(e['pages']) for e in reviewed), reviewed_sheets=sum(len(e['reading_sheets']) for e in reviewed),
        prior_partial_progress_sha256=sha(spec['prior_progress']), documents=reviewed)
    for name, value in [('source_facts.json', facts), ('visual_review_receipt.json', receipt)]:
        with (out / name).open('x') as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')
    print(dict(documents=len(documents), events=len(events), pages=receipt['reviewed_pages'], sheets=receipt['reviewed_sheets']))


if __name__ == '__main__':
    run(sys.argv[1])
