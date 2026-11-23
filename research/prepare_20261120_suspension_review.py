"""Assemble the reviewed November 20 issuer starts and fresh exchange status."""
from datetime import datetime, timezone

from pypdf import PdfReader

from asr_forward_v53 import current_session
from asr_suspension_policy_v141 import BASIS as VENDOR_BASIS
from asr_sse_suspension_policy_v237 import BASIS, REGISTRY, checked_registry
from research.verify_great_wall_cash_v148 import match
from run_cash_conservation_v139 import ROOT, read, sha, write

DAY = '2026-11-20'
SOURCE = 'research/asr_v237_sse_status_afterclose_20261120.json'
EXCHANGE = 'reports_v3/asr_v237/afterclose_sse_status_20261120/collection.json'
NEW_PDFS = 'reports_v3/asr_v216/status_originals_20261120/collection.json'
OLD_PDF = 'reports_v3/asr_v140/today_originals_20261119/collection.json'
OUTPUT = 'research/asr_v238_suspension_review_20261120.json'
VENDOR_PLAN = 'research/asr_v219_afterclose_suspensions.json'
VENDOR_COLLECTION = 'reports_v3/asr_v219/afterclose_suspensions_20261120/collection.json'
CASES = {
    'sh600185': ('2026-11-12', '1225677106', OLD_PDF, 1,
        r'自2026年11月12日（星期四）开市起开始停牌'),
    'sh600567': ('2026-11-19', '1225679960', NEW_PDFS, 2,
        r'本公司股票于2026年11月19日（星期四）开市起停牌，预计停牌时间不超过2个交易日。因相关方正在筹划涉及公司的重大事项及公司股票停牌'),
    'sz000635': ('2026-11-13', '1225680278', NEW_PDFS, 2,
        r'自2026年11月20日（星期五）上午开市起继续停牌'),
}


def prepare():
    now = datetime.now(timezone.utc)
    current_session(DAY,now)
    inputs = {REGISTRY:checked_registry()}
    for path in (SOURCE,EXCHANGE,NEW_PDFS,OLD_PDF):
        inputs[path] = sha(path)
    exchange = read(EXCHANGE)
    if exchange['protocol_sha256'] != inputs[SOURCE]:
        raise ValueError('Changed completed-session exchange receipt')
    checked_exchange = {entry['symbol']:entry for entry in exchange['results']}
    records = []
    for symbol,(first,anchor,receipt,page,pattern) in CASES.items():
        fresh_plan = f'research/asr_v219_afterclose_{symbol}.json'
        fresh_collection = f'reports_v3/asr_v219/afterclose_{symbol}_20261120/collection.json'
        for path in (fresh_plan,fresh_collection):
            inputs[path] = sha(path)
        report = read(fresh_collection)
        if not report['directory_complete'] or report['protocol_sha256']!=inputs[fresh_plan]:
            raise ValueError('Incomplete current directory for '+symbol)
        inputs.update(report['output_sha256'])
        fresh = read(read(fresh_plan)['data_directory']+'/catalog.json')
        earlier = read(f'research/asr_v146_status_{symbol}.json')['data_directory']+'/catalog.json'
        preclose = read(f'research/asr_v216_preclose_{symbol}.json')['data_directory']+'/catalog.json'
        inputs.update({path:sha(path) for path in (earlier,preclose)})
        before, morning = read(earlier), read(preclose)
        expected = {row['announcement_id']:(row['published_date'],row['title'],row['url'])
                    for row in [*before['rows'],*morning['rows']]}
        observed = {row['announcement_id']:(row['published_date'],row['title'],row['url']) for row in fresh['rows']}
        if observed != expected:
            raise ValueError('Fresh issuer directory changed and needs semantic review: '+symbol)
        original, = [row for row in read(receipt)['results'] if row['announcement_id']==anchor]
        response = original['response']
        path = response['file']
        if not original['ok'] or sha(path)!=response['sha256'] or observed[anchor][2]!=original['url']:
            raise ValueError('Original issuer identity changed')
        inputs[path] = response['sha256']
        text = PdfReader(ROOT/path).pages[page-1].extract_text()
        span, _ = match(text,pattern)
        fact = dict(symbol=symbol,first_suspended_session=first,through_session=DAY,
            semantic_originals_reviewed=True,no_contradictory_status_notice=True,
            catalog_protocol=fresh_plan,catalog_collection=fresh_collection,
            reviewed_announcement_ids=sorted(observed),anchor_announcement_id=anchor,
            primary_refs=[dict(collection=receipt,source_file=path,announcement_id=anchor,page=page,**span)])
        row = checked_exchange.get(symbol)
        if row and row['ok']:
            inputs[row['source_file']] = row['source_sha256']
            fact.update(basis=BASIS,exchange_status=dict(protocol=SOURCE,collection=EXCHANGE))
        elif symbol == 'sh600185':
            vendor = read(VENDOR_COLLECTION).get('receipt')
            if not vendor or not vendor['ok']:
                raise ValueError('Both Shanghai suspension sources were unavailable')
            vendor_directory = read(VENDOR_PLAN)['data_directory']
            paths = (VENDOR_PLAN,VENDOR_COLLECTION,vendor['file'],
                     vendor_directory+'/receipt.json',vendor_directory+'/request.json')
            inputs.update({path:sha(path) for path in paths})
            fact.update(basis=VENDOR_BASIS,closed_vendor_interval=dict(protocol=VENDOR_PLAN,collection=VENDOR_COLLECTION))
        else:
            fact['basis']='SAME_DAY_AFFIRMATIVE_CONTINUATION'
        records.append(fact)
    target = ROOT/OUTPUT
    write(target,dict(phase='v124-reviewed-current-announced-suspension-exclusions',
        day=DAY,reviewed_at=now.isoformat(),historical_pit_certified=False,records=records,input_sha256=inputs,
        semantic_review_notes='Fresh directories matched prior reviewed titles and the separately reviewed November 20 announcements. Issuer dates, exchange records or a verified closed provider interval bind each suspension.'))
    print(target)


if __name__=='__main__':
    prepare()
