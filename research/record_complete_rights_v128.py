"""Record all 44 gaps, preserving old reviews and distinguishing late evidence."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import sys

from pypdf import PdfReader
from record_complete_rights_v118 import evidence

ROOT = Path(__file__).resolve().parents[1]
NOTES = {
    'sh600673': ('SHARE_CREDIT_UNKNOWN', '自动计入未注明日期；上市日不能当记账日。'),
    'sz002401': ('ZERO_COMPONENT_PROOF_OUTSIDE_REGISTERED_DOMAIN', '实施后股本不变文字明确，但本轮零认证域只含字面零或披露增量整数的闭合表，未扩大规则。'),
    'sz002132': ('ZERO_COMPONENT_PROOF_OUTSIDE_REGISTERED_DOMAIN', '实施后股本不变文字明确；本轮未认证文字守恒证明，未默认零。'),
    'sz002007': ('ZERO_COMPONENT_AND_TAX_DOMAIN_UNKNOWN', '送股0.6；无独立披露的增加整数列，转增零推导及现代送股税域未认证。'),
    'sz002053': ('INCOMPLETE_COMPONENT_VECTOR', '总股本未变仅覆盖方案披露至实施前，不能证明实施后送转零。'),
    'sz002010': ('INCOMPLETE_COMPONENT_VECTOR', '总股本未变仅覆盖实施前，不能证明实施后送转零。'),
    'sh600561': ('INCOMPLETE_COMPONENT_VECTOR', '不转增有明确原文，送股零仍未证。'),
    'sz002675': ('CASH_COMPONENT_UNKNOWN', '转增2及闭合股本表不能证明现金零；后续公告落款2015为保留的印刷异常。'),
    'sh600511': ('INCOMPLETE_COMPONENT_VECTOR', '派送红股或转增是条件模板，不证明实际股份分配或零向量。'),
    'sh600276': ('SHARE_CREDIT_AND_TAX_DOMAIN_UNKNOWN', '现金0.135及送股0.2；记账语句未给日期，上市6/1不能当5/31记账；税域未认证。'),
}
FALSE_FIELDS = ('actual_cash_credit_verified', 'actual_tax_debit_verified',
    'individual_fractional_allocation_verified', 'new_share_tax_age_verified', 'full_PIT_certified')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def make_event(target, documents, parsed):
    transfer = target['symbol'] == 'sz002665'
    ident = target['primary_announcement_id']; doc = documents[ident]
    values = ('1.600000', '1.520000', '0.240000', '0.080000', '15.000000') if transfer else ('0.30', '0.285', '0.045', '0.015', '0')
    cash, net, short, medium, shares = map(D, values)
    event = dict(event_id='v128_' + target['symbol'] + '_' + target['ex_date'],
        symbol=target['symbol'], announcement_id=ident, announcement_date=doc['published_date'],
        record_date=target['record_date'], ex_date=target['ex_date'], pay_date=target['ex_date'],
        cash_per_share=str(cash / 10), bonus_per_share='0', transfer_per_share=str(shares / 10),
        announced_net_cash_per_share=str(net / 10), announced_short_supplement_per_old_share=str(short / 10),
        announced_medium_supplement_per_old_share=str(medium / 10), source_file=doc['source_file'],
        primary_sha256=doc['source_sha256'], primary_verified=True, market_scope='A_SHARE',
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL', tax_conflict=False,
        complete_evidence_latest_publication='2015-04-23' if transfer else '2015-06-10',
        retrospective_settlement_only=True, original_signal_pit_available=False,
        **{k:False for k in FALSE_FIELDS})
    patterns = {
        'cash_per_share': r'向全体股东每10股派' + (r'[0-9.]+元人民币现金' if transfer else r'发现金红利[0-9.]+元人民币现金'),
        'announced_net_cash_per_share': r'先按每10股派[0-9.]+元',
        'announced_short_supplement_per_old_share': r'持股1个月（含1个月）以内，每10股补缴税款[0-9.]+元',
        'announced_medium_supplement_per_old_share': r'持股1个月以上至1年（含1年）的，每10股补缴税款[0-9.]+元',
        'investor_scope': r'持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收',
        'fifo': r'根据先进先出的原则，以投资者证券账户为单位计算持股期限',
        'record_date': r'本次权益分派' + ('股权' if transfer else 'A股股权') + r'登记日为：2015年[0-9]+月[0-9]+日',
        'ex_date': r'除' + ('权除息' if transfer else '息') + r'日为：2015年[0-9]+月[0-9]+日',
        'pay_date': r'本公司此次委托中国结算深圳分公司代派的' + ('现金' if transfer else 'A股股东现金') + r'红利将于2015年[0-9]+月[0-9]+日通过股东托管证券公司（或其他托管机构）直接划入其资金账户',
        'base': r'以公司现有总股本[0-9,]+股为基数',
    }
    # The A/B document repeats the same net amount for B shares; bind the first
    # A-share tax clause, never relabel the QFII or foreign-person provisions.
    if not transfer:
        patterns['announced_net_cash_per_share'] = r'持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收，先按每10股派[0-9.]+元'
        patterns['ex_date'] = r'本次权益分派A股股权登记日为：2015年6月4日，除息日为：2015年6月5日'
    else:
        event.update(credit_date=event['ex_date'], first_trading_date=event['ex_date'], literal_mixed_coefficients=True)
        patterns.update(
            transfer_per_share=r'以资本公积金向全体股东每10股转增[0-9.]+股',
            credit_date=r'本次所送（转）股于2015年4月30日直接记入股东证券账户',
            first_trading_date=r'本次所送（转）的无限售流通股的起始交易日为2015年4月30日',
            allocation=r'若尾数相同时则在尾数相同者中由系统随机排序派发',
            table_header=r'本次变动前本次变动增减（\+，-）本次变动后数量比例送红股公积金转赠股数量比例',
            table_total=r'三、股份总数266,700,000100.00%0400,050,000666,750,000100.00%')
    event['field_evidence'] = {k:dict(announcement_id=ident, **evidence(parsed[ident], pattern)) for k, pattern in patterns.items()}
    if transfer:
        event['literal_zero_components'] = dict(components=['bonus_per_share'], literal=True,
            basis='EXPLICIT_ZERO_IN_LABELED_TOTAL_CAPITAL_TABLE', table_bonus_added=0,
            before=266700000, transfer_added=400050000, after=666750000)
    else:
        other = '1201127605'
        for name, pattern in {
            'explicit_no_shares': r'2014年度不送红股也不进行资本公积转增股本。',
            'same_event': r'以2014年12月31日总股本756,909,905股为基数，向全体股东每10股派发现金红利0.30元（含税），共计派发现金人民币22,707,297.15元',
            'implementation_reference': r'公司于2015年5月28日发布《方大集团股份有限公司2014年度权益分派实施公告》\(公告编号：2015-18\)',
        }.items(): event['field_evidence'][name] = dict(announcement_id=other, **evidence(parsed[other], pattern))
        event['literal_zero_components'] = dict(components=['bonus_per_share','transfer_per_share'], literal=True,
            basis='EXPLICIT_NEGATIVE_SAME_EVENT_LATER_CONFIRMATION',
            evidence_announcement_id=other, evidence_publication_date=documents[other]['published_date'])
        event['share_credit_clock_applicable'] = event['new_share_trading_clock_applicable'] = False
    event['source_bindings'] = [dict(announcement_id=i, page=n, start=0, end=len(t), quote=t)
        for i in target['announcement_ids'] for n, t in enumerate(parsed[i], 1)]
    return event


def run(protocol):
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    inventory, prior = read(spec['inventory']), read(spec['prior_source_facts'])
    manifest = read(spec['page_manifest']); dates = read(spec['date_facts'])
    output = ROOT / spec['output_directory']
    if output.exists(): assert not any(output.iterdir()), 'Never overwrite a completed or partial source record'
    output.mkdir(parents=True, exist_ok=True)
    documents, parsed = [], {}
    for packet in manifest['documents']:
        doc = deepcopy(packet['document']); ident = doc['announcement_id']
        pages = [p.extract_text() or '' for p in PdfReader(ROOT / doc['source_file']).pages]; parsed[ident] = pages
        assert all((ROOT / p['text_file']).read_bytes() == t.encode() for p, t in zip(packet['pages'], pages, strict=True))
        date_doc = next(d for d in dates['documents'] if d['announcement_id'] == ident)
        documents.append(dict(doc, source_role=date_doc['source_role'], complete_financial_text_reviewed=True,
            pages=deepcopy(packet['pages'])))
    docs = {d['announcement_id']:d for d in documents}; events, readiness = [], []
    for target in inventory['targets']:
        if target['review_origin'] == 'INHERIT_V118A_INCOMPLETE_REVIEW':
            row = next(r for r in prior['readiness'] if (r['symbol'],r['ex_date']) == (target['symbol'],target['ex_date']))
            assert row['complete_terms_verified'] is False; readiness.append(deepcopy(row)); continue
        ready = target['symbol'] in ('sz002665', 'sz000055')
        if ready: events.append(make_event(target, docs, parsed))
        status, note = ('COMPLETE_ISSUER_TERMS_SIMULATION_CANDIDATE', '独立来源审计通过后仅用于回溯结算，不进入冻结信号。') if ready else NOTES.get(target['symbol'], ('INCOMPLETE_COMPONENT_VECTOR', '现金方案没有同时明示送股及转增零；缺项保持未知。'))
        readiness.append(dict(target, status=status, review_note=note, complete_terms_verified=ready,
            settlement_simulation_candidate=ready, actual_broker_reconciled=False, full_PIT_certified=False,
            source_bindings=[dict(announcement_id=i,page=n,start=0,end=len(t),quote=t)
                for i in target['announcement_ids'] for n,t in enumerate(parsed[i],1)]))
    write(output / 'source_facts.json', dict(documents=documents, readiness=readiness, accepted_events=events))
    reviewed = [('1200889742',1),('1200889742',2),('1201127605',1),('1201072065',1),('1201072065',2),('1202348048',2)]
    write(output / 'financial_table_review_receipt.json', dict(reviewed_at=datetime.now(timezone.utc).isoformat(),
        method='All27 financial texts /72pages read earlier in this continuous task. Six existing original-resolution page PNGs re-inspected; remaining visual review inherited from sealed v126 receipt. No new render or download.',
        newly_reviewed_table_pages=[dict(announcement_id=i, **docs[i]['pages'][n-1]) for i,n in reviewed],
        inherited_visual_receipt=spec['visual_receipt'], inherited_visual_receipt_sha256=sha(spec['visual_receipt']),
        new_visual_pages=6, total_source_documents=27, total_source_pages=72, new_http_requests=0,
        new_account_replays=0, qualified_win_rate=None))
    print(dict(targets=len(readiness), new_documents=len(documents), accepted_events=len(events)))


if __name__ == '__main__': run(sys.argv[1])
