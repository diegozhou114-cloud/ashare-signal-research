"""Write the completed human/agent page review; no prices, returns or network."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'reports_v3/asr_v126/primary_record_dates_20261119'
MANIFEST = 'reports_v3/asr_v126/record_date_pages_20261119/page_manifest.json'
UNVERIFIED = ('complete_terms_verified', 'account_credit_verified',
    'fractional_allocation_verified', 'new_share_tax_age_verified',
    'pit_identity_verified', 'future_event_completeness_verified', 'broker_reconciled')
# Transcribed from the full text AND the 28 rendered reading sheets, in the
# previously committed date/security order. These are not ex-date-minus-one.
DATES = {
    '1200881388': ('2015-04-28','2015-04-29'),
    '1200831188': ('2015-04-20','2015-04-21'),
    '1200889742': ('2015-04-29','2015-04-30'),
    '1200957870': ('2015-04-29','2015-04-30'),
    '1200948475': ('2015-05-06','2015-05-07'),
    '1200961812': ('2015-05-11','2015-05-12'),
    '1201066500': ('2015-06-01','2015-06-02'),
    '1201072065': ('2015-06-04','2015-06-05'),
    '1201088900': ('2015-06-09','2015-06-10'),
    '1201212512': ('2015-07-03','2015-07-06'),
    '1201624384': ('2015-09-29','2015-09-30'),
    '1202348048': ('2016-06-06','2016-06-07'),
    '1202352740': ('2016-06-08','2016-06-13'),
    '1202368085': ('2016-06-21','2016-06-22'),
    '1202465401': ('2016-07-15','2016-07-18'),
    '1202474226': ('2016-07-21','2016-07-22'),
    '1202538889': ('2016-08-11','2016-08-12'),
    '1202562273': ('2016-08-11','2016-08-12'),
    '1202599867': ('2016-08-29','2016-08-30'),
    '1202657915': ('2016-08-29','2016-08-30'),
    '1202727096': ('2016-10-11','2016-10-12'),
    '1203473826': ('2017-05-11','2017-05-12'),
    '1203515714': ('2017-05-11','2017-05-12'),
    '1203485637': ('2017-05-15','2017-05-16'),
    '1203546059': ('2017-05-26','2017-05-31'),
}
CONFIRMATIONS = {'1200957870','1202562273','1202657915','1203515714'}


def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact_pages(texts):
    chars, locations = [], []
    for page, text in enumerate(texts,1):
        ignored = [m.span() for m in re.finditer(r'(?m)^\s*(?:\d+|第\s*\d+\s*页\s*/?\s*共\s*\d+\s*页)\s*$',text)]
        for offset,char in enumerate(text):
            if not char.isspace() and not any(a <= offset < b for a,b in ignored):
                chars.append(char); locations.append((page,offset))
    return ''.join(chars),locations


def fragments(texts, locations):
    result = []
    for page in dict.fromkeys(p for p,o in locations):
        offsets = [o for p,o in locations if p == page]
        start,end = min(offsets),max(offsets)+1
        result.append(dict(page=page,start=start,end=end,quote=texts[page-1][start:end]))
    return result


def date_quote(texts, field, value, aid):
    flat,loc = compact_pages(texts)
    if aid in ('1203473826','1203546059'):
        label = r'股份类别股权登记日最后交易日除权（息）日(?:新增无限售条件流通股份上市日)?现金红利发放日Ａ股'
        pattern = label + r'\d{4}/\d{1,2}/\d{1,2}－\d{4}/\d{1,2}/\d{1,2}(?:\d{4}/\d{1,2}/\d{1,2}){1,2}'
    else:
        label = ('A股股权登记日' if aid in ('1200961812','1201072065') else '股权登记日') if field == 'record_date' else r'(?:除权除息日|除权（息）日|除息日)'
        year,month,day = map(int,value.split('-'))
        pattern = label + rf'(?:为)?[:：]?{year}年{month}月{day}日'
    matches = list(re.finditer(pattern,flat))
    assert matches,(aid,field,value)
    return [dict(fragments=fragments(texts,loc[m.start():m.end()])) for m in matches]


def context_quote(texts, phrase):
    flat,loc = compact_pages(texts)
    start = flat.index(phrase)
    return fragments(texts,loc[start:start+len(phrase)])


def run():
    manifest = json.loads((ROOT / MANIFEST).read_text())
    PUBLIC.mkdir(parents=True,exist_ok=False)
    documents,reviewed = [],[]
    for entry in manifest['documents']:
        meta = entry['document']; aid = meta['announcement_id']
        texts = [(ROOT / p['text_file']).read_text() for p in entry['pages']]
        fact = dict(meta,market_scope='A_SHARE',**dict.fromkeys(UNVERIFIED,False))
        role = ('SUPERSEDED_DATE_IMPLEMENTATION' if aid == '1200831188' else
            'DATE_REVISION_NOTICE' if aid == '1200870751' else
            'CONTEXT_ONLY_NO_NAMED_A_SHARE_DATES' if aid == '1201127605' else
            'SAME_EVENT_SUBSEQUENT_CONFIRMATION' if aid in CONFIRMATIONS else 'PRIMARY_IMPLEMENTATION')
        fact.update(source_role=role,adopted_for_event=role == 'PRIMARY_IMPLEMENTATION',
            record_date_primary_verified=False,ex_date_primary_verified=False,contextual_date_quotes={})
        if aid in DATES:
            fact.update(zip(('record_date','ex_date'),DATES[aid]))
            fact['contextual_date_quotes'] = {f:date_quote(texts,f,fact[f],aid) for f in ('record_date','ex_date')}
            fact['event_key'] = fact['symbol'] + ':' + fact['ex_date']
            fact['record_date_primary_verified'] = fact['ex_date_primary_verified'] = role != 'SUPERSEDED_DATE_IMPLEMENTATION'
        if aid == '1200870751':
            fact.update(revises_announcement_id='1200831188',replacement_announcement_id='1200889742',
                context_quotes=context_quote(texts,'公司研究确定修正本次权益分派的实施日期。') +
                    context_quote(texts,'更改后的实施日期详见随后另行公告更新版的《2014年年度权益分派实施公告》。'))
        if aid == '1201127605':
            fact.update(context_quotes=context_quote(texts,'鉴于公司2014年度权益分派方案已于2015年6月9日实施完毕'),
                note='This whole A/B event completion date does not replace A-share Jun4 record/Jun5 ex-date.')
        if aid == '1202657915':
            fact.update(context_quotes=context_quote(texts,'2015年8月31日'),
                note='Printed signature says 2015 despite 2016 title/content/metadata; corroboration only, never the primary event.')
        documents.append(fact)
        reviewed.append(dict(announcement_id=aid,source_file=meta['source_file'],source_sha256=meta['source_sha256'],
            pages=[dict(p,visually_reviewed=True) for p in entry['pages']],reading_sheets=entry['reading_sheets']))
    events = []
    for fact in documents:
        if not fact['adopted_for_event']: continue
        events.append({k:fact[k] for k in ('event_key','symbol','record_date','ex_date')} |
            dict(primary_announcement_id=fact['announcement_id'],
                confirmation_announcement_ids=[d['announcement_id'] for d in documents
                    if d['source_role'] == 'SAME_EVENT_SUBSEQUENT_CONFIRMATION' and d['event_key'] == fact['event_key']],
                record_date_primary_verified=True,ex_date_primary_verified=True,complete_terms_verified=False))
    stamp = datetime.now(timezone.utc).isoformat()
    facts = dict(status='V126_REVIEWED_DATES_PENDING_INDEPENDENT_AUDIT',reviewed_at=stamp,
        documents=documents,events=sorted(events,key=lambda r:r['event_key']),new_http_requests=0,
        new_account_replays=0,new_model_fits=0,qualified_win_rate=None)
    receipt = dict(reviewed_at=stamp,reviewer='Codex full-page text and visual review; not external review',
        page_manifest_sha256=sha(MANIFEST),reviewed_documents=len(reviewed),reviewed_pages=72,reviewed_sheets=28,
        documents=reviewed)
    for name,value in [('source_facts.json',facts),('visual_review_receipt.json',receipt)]:
        with (PUBLIC / name).open('x') as f:
            json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(dict(documents=len(documents),events=len(events),pages=72,sheets=28))


if __name__ == '__main__': run()
