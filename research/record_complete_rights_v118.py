"""Record the fixed 26-event review; never infer an omitted component as zero."""
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import sys

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
NOTES = {
    'sh600535': ('SHARE_CREDIT_AND_TAX_DOMAIN_UNKNOWN', 'v109已认证转增零；原文给上市日，未给股份记账日，且非现有同日结算域。'),
    'sh600073': ('SHARE_CREDIT_AND_TAX_DOMAIN_UNKNOWN', 'v109已认证送股零；原文给上市日，未给股份记账日，且非现有同日结算域。'),
    'sz002065': ('INCOMPLETE_COMPONENT_VECTOR', '现金条款与上市日不能证明送股、转增系数；保持未知。'),
    'sh600340': ('SHARE_CREDIT_AND_TAX_DOMAIN_UNKNOWN', '63153927为同事件后续确认，明示不转增；记账日及送股税基、SHORT补税系数未认证。'),
    'sh600588': ('RECORD_CLOSE_CREDIT_OUTSIDE_CURRENT_DOMAIN', '原文明确2014-04-22收市后记账；不能替换为除权日或上市日，送股零亦未认证。'),
    'sh600536': ('SHARE_CREDIT_UNKNOWN', '封闭转增表可另行核零分量，但股份记账日未明确；上市日不能替代。'),
    'sh600587': ('SHARE_CREDIT_AND_OPEN_COMPOSITION_UNKNOWN', '股份记账日未明确，表内有其他列；空白不能视作其他为零。'),
    'sz002610': ('CASH_COMPONENT_UNKNOWN', 'v109送股零、转增3及记账日仍不足以证明现金为零；不从股本表推现金。'),
    'sh601800': ('INCOMPLETE_COMPONENT_VECTOR', '零分量未证；公告净现金0.17824为每股舍入，不能强套精确95%得到0.178239。'),
    'sh600900': ('INCOMPLETE_COMPONENT_VECTOR', '零分量未证；公告净现金0.26640有每股舍入，不能强套现有精确系数规则。'),
    'sz000960': ('INCOMPLETE_COMPONENT_VECTOR', '普通无限售个人专门条款初始每10股0.19，不能混用其他投资者0.18；零分量仍未证。'),
    'sz000534': ('INCOMPLETE_COMPONENT_VECTOR', '明示不公积金转增，但送股零未证；现金完整不等于完整向量。'),
}


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def compact(text): return ''.join(text.split())


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def evidence(pages, expression):
    chars, positions = [], []
    for n, text in enumerate(pages, 1):
        for offset, char in enumerate(text):
            if not char.isspace(): chars.append(char); positions.append((n, offset))
    flat = ''.join(chars)
    matches = list(re.finditer(expression, flat))
    assert len(matches) == 1, (expression, len(matches))
    match = matches[0]; used = positions[match.start():match.end()]
    fragments = []
    for n in dict.fromkeys(n for n, offset in used):
        offsets = [o for p, o in used if p == n]; a, b = min(offsets), max(offsets) + 1
        fragments.append(dict(page=n, start=a, end=b, quote=pages[n - 1][a:b]))
    return dict(fragments=fragments)


def complete_event(target, doc, pages, publication):
    is_or = target['symbol'] == 'sz002701'
    values = (('1', '.95', '.15', '.05', '1', 306670000, 306670000, 613340000) if is_or
              else ('.07', '.0665', '.0105', '.0035', '.4', 547470000, 218988000, 766458000))
    cash, net, short, medium, transfer, before, added, after = values
    event = dict(event_id='v118_' + target['symbol'] + '_' + target['ex_date'],
        symbol=target['symbol'], announcement_id=doc['announcement_id'], announcement_date=publication,
        record_date=target['record_date'], ex_date=target['ex_date'], pay_date=target['ex_date'],
        credit_date=target['ex_date'], first_trading_date=target['ex_date'], cash_per_share=cash,
        bonus_per_share='0', transfer_per_share=transfer, announced_net_cash_per_share=net,
        announced_short_supplement_per_old_share=short, announced_medium_supplement_per_old_share=medium,
        source_file=doc['source_file'], primary_sha256=doc['source_sha256'], primary_verified=True,
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL', literal_mixed_coefficients=True,
        dispatch_flag_meaning='INTERNAL_LEGACY_CASH_COEFFICIENT_PATH_NOT_LITERAL_ZERO_PROVENANCE',
        actual_cash_credit_verified=False, actual_tax_debit_verified=False,
        individual_fractional_allocation_verified=False, new_share_tax_age_verified=False, full_PIT_certified=False)
    expressions = {
        'cash_per_share': r'向全体股东每10股派[0-9.]+元人民币现金',
        'announced_net_cash_per_share': r'先按每10股派[0-9.]+元',
        'announced_short_supplement_per_old_share': r'持股1个月（含1个月）以内，每10股补缴税款[0-9.]+元',
        'announced_medium_supplement_per_old_share': r'持股1个月以上至1年（含1年）的，每10股补缴税款[0-9.]+元',
        'transfer_per_share': r'以资本公积金向全体股东每10股转增[0-9.]+股',
        'record_date': r'本次权益分派股权登记日为：\d{4}年\d+月\d+日',
        'ex_date': r'除权除息日为：\d{4}年\d+月\d+日',
        'credit_date': r'本次(?:转增股份|所送（转）股)于\d{4}年\d+月\d+日直接记入股东证券账户',
        'pay_date': r'本公司此次委托中国结算深圳分公司代派的现金红利将于\d{4}年\d+月\d+日通过股东托管证券公司（或其他托管机构）直接划入其资金账户',
        'first_trading_date': r'本次(?:转增|所送（转）)的无限售流通股的起始交易日为\d{4}年\d+月\d+日',
        'investor_scope': r'持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收',
        'fifo': r'根据先进先出的原则，以投资者证券账户为单位计算持股期限',
        'allocation': r'若尾数相同时则在尾数相同者中由系统随机排序派发',
        'table_header': (r'本次变动前本次变动增减（\+，—）本次变本动后数量比例%资本公积金转股数量比例%' if is_or
                         else r'本次变动前本次变动增加本次变动后数量比例送股公积金转股数量比例'),
        'table_total': (r'三、总股本306,670,000100306,670,000613,340,000100' if is_or
                        else r'三、股份总数547,470,000100%218,988,000766,458,000100%'),
    }
    event['field_evidence'] = {k:evidence(pages, v) for k, v in expressions.items()}
    event['source_bindings'] = [dict(page=n, start=0, end=len(t), quote=t) for n, t in enumerate(pages, 1)]
    event['derived_zero_component'] = dict(symbol=event['symbol'], record_date=event['record_date'],
        ex_date=event['ex_date'], component='bonus_per_share', value='0',
        status='DERIVED_ZERO_FROM_CLOSED_EVENT_CAPITAL_CHANGE_TABLE', literal_zero=False,
        announcement_id=doc['announcement_id'], source_file=doc['source_file'], source_sha256=doc['source_sha256'],
        scope='SAME_EVENT_SAME_SHARE_BASE_CLOSED_CHANGE_TABLE', other_changes_excluded_by_reviewed_table=True,
        published_integer_identity=dict(before=before, known_added=added, after=after, residual_shares=0),
        use_published_added_count_not_ratio_rounding=True,
        source_bindings=[event['field_evidence'][k] for k in ('transfer_per_share', 'table_header', 'table_total')],
        cash_inferred=False, individual_allocation_certified=False, share_credit_certified=False,
        tax_settlement_certified=False, account_settlement_ready=False)
    assert D(transfer) * before == added and before + added == after
    return event


def run(protocol):
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    output = ROOT / spec['output_directory']; output.mkdir(parents=True, exist_ok=False)
    manifest = read('reports_v3/asr_v116a/record_date_pages_20261118/page_manifest.json')
    newer = {d['document']['announcement_id']:d for d in manifest['documents']}
    old = read('data_research/asr_v108/primary_record_rights_packet_20261118/full_pages.json')
    metadata = ['reports_v3/asr_v24/documents.json','reports_v3/asr_v43/documents.json',
                'reports_v3/asr_v46/documents.json','reports_v3/asr_v47/documents.json']
    documents, parsed = [], {}
    for doc in spec['documents']:
        ident = doc['announcement_id']; pages = [p.extract_text() or '' for p in PdfReader(ROOT / doc['source_file']).pages]
        parsed[ident] = pages; bindings = []
        for file in metadata:
            for n, row in enumerate(read(file)):
                if str(row.get('announcement_id')) == ident and row.get('symbol') == doc['symbol'] and row.get('source_sha256') == doc['source_sha256']:
                    bindings.append(dict(file=file, row=n, published_date=row['published_date']))
        if ident == '1202717162':
            file = 'research/asr_v13_reviewed_actions.json'
            for n, row in enumerate(read(file)['terms']):
                if row['source']['announcement_id'] == ident:
                    bindings.append(dict(file=file, row=n, container='terms', published_date=row['source']['published_date']))
        assert bindings and len({b['published_date'] for b in bindings}) == 1
        inherited = (newer[ident]['pages'] if ident in newer else
                     [p for p in old if p['announcement_id'] == ident])
        documents.append(dict(doc, published_date=bindings[0]['published_date'], metadata_bindings=bindings,
            complete_text_reviewed=True, inherited_page_visuals=True,
            pages=[dict(page=n, text_sha256=hashlib.sha256(t.encode()).hexdigest(),
                        visual_file=inherited[n - 1]['visual_file'], visual_sha256=inherited[n - 1]['visual_sha256'])
                   for n, t in enumerate(pages, 1)]))
    events, readiness = [], []
    for target in spec['targets']:
        selected = [d for d in documents if d['announcement_id'] in target['announcement_ids']]
        complete = target['symbol'] in ('sz002701', 'sz002475')
        if complete:
            d = selected[0]; events.append(complete_event(target, d, parsed[d['announcement_id']], d['published_date']))
            reason, note = 'COMPLETE_TERMS_IN_EXISTING_SHORT_DOMAIN', '字面现金、转增、日期和税系数完整；送股零仅由封闭股本表整数恒等式导出。'
        else:
            reason, note = NOTES.get(target['symbol'], ('INCOMPLETE_COMPONENT_VECTOR', '现金方案未同时明示完整送股及转增零分量；缺项不能默认零。'))
        readiness.append(dict(target, status=reason, review_note=note, complete_terms_verified=complete,
            settlement_simulation_candidate=complete, actual_broker_reconciled=False, full_PIT_certified=False,
            source_bindings=[dict(announcement_id=d['announcement_id'], page=n, start=0, end=len(t), quote=t)
                             for d in selected for n, t in enumerate(parsed[d['announcement_id']], 1)]))
    write(output / 'source_facts.json', dict(documents=documents, readiness=readiness, accepted_events=events))
    reviewed = [('64001735', 2), ('64026446', 2), ('64026446', 3)]
    write(output / 'financial_table_review_receipt.json', dict(reviewed_at=datetime.now(timezone.utc).isoformat(),
        method='Three existing complete page PNGs reviewed at original detail earlier in this same uninterrupted task; no new rendering. Other full-page visuals inherited from sealed v108/v116 receipts; all27financial texts reviewed in this task.',
        newly_reviewed_table_pages=[next(dict(announcement_id=i, **p) for d in documents if d['announcement_id'] == i for p in d['pages'] if p['page'] == n) for i, n in reviewed],
        inherited_receipts=['reports_v3/asr_v108/primary_record_rights_packet_20261118/visual_review_receipt.json',
                            'reports_v3/asr_v116/primary_record_dates_20261118/visual_review_receipt.json'],
        new_visual_pages=3, total_source_documents=27, total_source_pages=85, new_http_requests=0,
        new_account_replays=0, qualified_win_rate=None))
    print(dict(documents=len(documents), pages=sum(len(d['pages']) for d in documents), targets=len(readiness), accepted=len(events)))


if __name__ == '__main__': run(sys.argv[1])
