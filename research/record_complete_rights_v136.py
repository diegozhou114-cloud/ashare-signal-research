"""Two modern issuer-term transcripts; source certification is not ledger approval."""
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from pypdf import PdfReader
from record_complete_rights_v118 import evidence

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('actual_cash_credit_verified', 'actual_tax_debit_verified',
    'individual_fractional_allocation_verified', 'new_share_tax_age_verified',
    'full_PIT_certified', 'original_signal_pit_available', 'ledger_domain_implementation_verified')


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def make_event(target, packet, texts):
    ident = target['primary_announcement_id']; meta = packet['document']
    xhc = ident == '1204982636'
    cash, transfer, short, medium = map(D, ('7.00', '7.00', '1.40', '.70') if xhc else ('.500000', '2', '.100000', '.050000'))
    event = dict(event_id='v136_' + target['symbol'] + '_' + target['ex_date'],
        symbol=target['symbol'], announcement_id=ident, announcement_date=meta['published_date'],
        record_date=target['record_date'], ex_date=target['ex_date'], pay_date=target['ex_date'],
        credit_date=target['ex_date'], first_trading_date=target['ex_date'],
        cash_per_share=str(cash / 10), bonus_per_share='0', transfer_per_share=str(transfer / 10),
        announced_net_cash_per_share=str(cash / 10), announced_short_supplement_per_old_share=str(short / 10),
        announced_medium_supplement_per_old_share=str(medium / 10),
        net_cash_basis='ORDINARY_INDIVIDUAL_TEMPORARILY_NO_WITHHOLDING_NOT_QFII_NET',
        tax_regime='modern', market_scope='A_SHARE', investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',
        source_file=meta['source_file'], primary_sha256=meta['source_sha256'], primary_verified=True,
        complete_evidence_latest_publication=meta['published_date'], retrospective_settlement_only=True,
        tax_conflict=False, literal_mixed_coefficients=True, **dict.fromkeys(FALSE_FIELDS, False))
    date = r'\d{4}年\d+月\d+日'
    expressions = dict(
        cash_per_share=r'向全体股东每10股派[0-9.]+元人民币现金',
        transfer_per_share=r'以资本公积金向全体股东每10股转增' + ('7.00' if xhc else '2') + r'股',
        bonus_per_share=r'送红股0股' if xhc else r'不送红股。',
        unchanged_adoption=r'本次实施的分配方案与股东大会审议通过的分配方案一致',
        investor_and_initial_tax=r'持有首发后限售股、股权激励限售股及无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税，待个人转让股票时',
        fifo=r'根据先进先出的原则，以投资者证券账户为单位计算持股期限',
        announced_short_supplement_per_old_share=r'持股1个月（含1个月）以内，每10股补缴税款[0-9.]+元',
        announced_medium_supplement_per_old_share=r'持股1个月以上至1年（含1年）的，每10股补缴税款[0-9.]+元',
        long_exemption=r'持股超过1年的，不需补缴税款',
        record_date=r'本次' + ('分红派息' if xhc else '权益分派') + r'股权登记日为：' + date,
        ex_date=r'除权除息日为：' + date,
        credit_date=r'本次' + ('所送（转）股' if xhc else '所转增股份') + r'于' + date + r'直接记入股东证券账户',
        first_trading_date=r'本次' + ('所送（转）' if xhc else '所转') + r'的无限售条件流通股的起始交易日为' + date,
        pay_date=r'本公司此次委托中国结算深圳分公司代派的' + ('股息' if xhc else 'A股股东现金红利') + r'将于' + date + r'通过股东托管证券公司（或其他托管机构）直接划入其资金账户',
        allocation=r'若尾数相同时则在尾数相同者中由系统随机排序派发',
        base=r'以公司现有总股本[0-9,]+股为基数',
        table_total=(r'三、总股本1,263,919,000100.00884,743,3002,148,662,300100.00' if xhc else
            r'三、总股本2,601,305,797100.00%520,261,1593,121,566,956100.00%'))
    event['field_evidence'] = {k:dict(announcement_id=ident, **evidence(texts, regex)) for k, regex in expressions.items()}
    event['literal_zero_components'] = dict(components=['bonus_per_share'], literal=True,
        basis='EXPLICIT_APPROVED_PLAN_ZERO_WITH_IDENTICAL_IMPLEMENTATION_IN_SAME_PDF')
    event['aggregate_capital_table'] = dict(zip(('before', 'added', 'after'),
        (1263919000, 884743300, 2148662300) if xhc else (2601305797, 520261159, 3121566956)))
    event['source_bindings'] = [dict(announcement_id=ident, page=n, start=0, end=len(t), quote=t)
        for n, t in enumerate(texts, 1)]
    return event


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, digest in spec['frozen_sha256'].items(): assert sha(p) == digest, p
    inventory, prior, manifest = map(read, (spec['inventory'], spec['prior_source_facts'], spec['page_manifest']))
    packets = {p['document']['announcement_id']:p for p in manifest['documents']}
    output = ROOT / spec['output_directory']; output.mkdir(parents=True, exist_ok=False)
    documents, events, readiness, reviewed = [], [], [], []
    for target in inventory['targets']:
        if target['review_origin'] == 'INHERIT_V128_UNKNOWN':
            readiness.append(dict(target, complete_terms_verified=False, review_status='INHERITED_UNKNOWN',
                inherited_review=prior['readiness'][target['prior_review_index']]))
            continue
        ready = target['selected_for_complete_financial_review']
        readiness.append(dict(target, complete_terms_verified=ready,
            review_status='COMPLETE_ISSUER_SOURCE_ONLY_PENDING_AUDIT' if ready else 'OUTSIDE_LITERAL_ZERO_SCREEN_STILL_UNKNOWN',
            ledger_domain_implementation_verified=False, actual_broker_reconciled=False))
        if not ready: continue
        packet = packets[target['primary_announcement_id']]; meta = packet['document']
        texts = [p.extract_text() or '' for p in PdfReader(ROOT / meta['source_file']).pages]
        for page, text in zip(packet['pages'], texts, strict=True):
            assert (ROOT / page['text_file']).read_bytes() == text.encode('utf-8')
        documents.append(dict(meta, pages=packet['pages'], complete_financial_text_reviewed=True))
        events.append(make_event(target, packet, texts))
        reviewed.append(dict(announcement_id=meta['announcement_id'],
            reading_sheets=packet['reading_sheets'], pages=[dict(p, visually_reviewed=True) for p in packet['pages']]))
    write(output / 'source_facts.json', dict(documents=documents, readiness=readiness, accepted_events=events,
        scope='ISSUER_TERMS_ONLY_NO_NEW_LEDGER_OR_ACCOUNT_REPLAY', protocol_sha256=sha(protocol)))
    write(output / 'financial_review_receipt.json', dict(reviewed_at=datetime.now(timezone.utc).isoformat(),
        method='Two original three-page reading sheets actually displayed and inspected; all six source texts read. Other38 new-date financial completeness is not certified;42 earlier unknown reviews inherited.',
        documents=reviewed, reviewed_documents=len(reviewed), reviewed_pages=6, reviewed_reading_sheets=2,
        inherited_visual_receipt_sha256=sha(spec['visual_receipt']),
        new_http_requests=0, new_account_replays=0, qualified_win_rate=None))
    print(dict(targets=len(readiness), source_candidates=len(events), financial_pages=6, account_replays=0))


if __name__ == '__main__': run(sys.argv[1])
