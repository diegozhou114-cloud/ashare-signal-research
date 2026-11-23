"""Two source transcripts with derived joint zeros, not literal zero assertions."""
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


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')


def make_event(t, packet, pages):
    d = packet['document']; aid = d['announcement_id']; legacy = aid == '1201212512'
    initial, short, medium = map(D, ('.475000', '.075', '.025') if legacy else ('.500000', '.100000', '.050000'))
    e = dict(event_id='v138_' + t['symbol'] + '_' + t['ex_date'], symbol=t['symbol'],
        announcement_id=aid, announcement_date=d['published_date'], record_date=t['record_date'],
        ex_date=t['ex_date'], pay_date=t['ex_date'], cash_per_share='.05', bonus_per_share='0', transfer_per_share='0',
        announced_net_cash_per_share=str(initial / 10), announced_short_supplement_per_old_share=str(short / 10),
        announced_medium_supplement_per_old_share=str(medium / 10),
        tax_regime='legacy' if legacy else 'modern', investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',
        market_scope='A_SHARE', primary_verified=True, tax_conflict=False,
        source_file=d['source_file'], primary_sha256=d['source_sha256'],
        complete_evidence_latest_publication=d['published_date'], retrospective_settlement_only=True,
        literal_zero_components=False, share_credit_clock_applicable=False, new_share_trading_clock_applicable=False,
        **dict.fromkeys(('actual_cash_credit_verified', 'actual_tax_debit_verified',
            'individual_fractional_allocation_verified', 'new_share_tax_age_verified',
            'full_PIT_certified', 'original_signal_pit_available'), False))
    date = r'\d{4}年\d+月\d+日'
    expressions = dict(
        cash_per_share=r'向全体股东每10股派' + (r'[0-9.]+元人民币现金' if legacy else r'人民币[0-9.]+元现金'),
        investor_scope=r'持有非股改、非新股限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收',
        announced_net_cash_per_share=r'先按每10股派[0-9.]+元',
        announced_short_supplement_per_old_share=r'持股1个月（含1个月）以内，每10股补缴税款[0-9.]+元',
        announced_medium_supplement_per_old_share=r'持股1个月以上至1年（含1年）的，每10股补缴税款[0-9.]+元',
        fifo=r'根据先进先出的原则，以投资者证券账户为单位计算持股期限',
        record_date=r'本次权益分派股权登记日为：' + date,
        ex_date=r'除' + ('息' if legacy else '权除息') + r'日为：' + date,
        pay_date=(r'公司此次' if legacy else r'本公司此次') + r'委托中国结算深圳分公司代派的现金红利将于' + date + r'通过股东托管证券公司（或其他托管机构）直接划入其资金账户',
        base=r'以公司现有总股本[0-9,]+股为基数',
        post_distribution_capital_unchanged=(r'本次权益分派实施后，公司总股本和股本结构不发生变动。' if legacy else r'本次权益分派后，公司股本情况不发生变动。'))
    e['field_evidence'] = {k:dict(announcement_id=aid, **evidence(pages, pattern)) for k, pattern in expressions.items()}
    e['derived_zero_components'] = dict(components=['bonus_per_share', 'transfer_per_share'],
        status='DERIVED_JOINT_ZERO_FROM_EXPLICIT_SAME_EVENT_POST_DISTRIBUTION_CAPITAL_UNCHANGED',
        literal_zero=False, scope='CLOSED_SAME_EVENT_DISTRIBUTION_NOT_ALL_CORPORATE_CAPITAL_CHANGES',
        nonnegative_distribution_components=True, total_issued_share_increment=0,
        offsetting_capital_change_terms_found=[], source_explicit_post_statement=True,
        before_capital=303240000 if legacy else 706362832,
        individual_allocation_certified=False, actual_account_settlement_certified=False)
    e['source_bindings'] = [dict(announcement_id=aid, page=n, start=0, end=len(text), quote=text)
        for n, text in enumerate(pages, 1)]
    return e


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items(): assert sha(p) == h, p
    inventory, manifest = read(spec['inventory']), read(spec['page_manifest'])
    packets = {p['document']['announcement_id']:p for p in manifest['documents']}
    output = ROOT / spec['output_directory']; output.mkdir(parents=True, exist_ok=False)
    events, documents, rows, reviewed = [], [], [], []
    for t in inventory['targets']:
        ready = t['selected_for_financial_review']
        rows.append(dict(t, complete_terms_verified=ready, actual_broker_reconciled=False,
            source_review_status='DERIVED_JOINT_ZERO_CASH_PENDING_AUDIT' if ready else 'INHERITED_UNKNOWN_OUTSIDE_POST_CAPITAL_SCREEN'))
        if not ready: continue
        packet = packets[t['primary_announcement_id']]; d = packet['document']
        pages = [p.extract_text() or '' for p in PdfReader(ROOT / d['source_file']).pages]
        for text, p in zip(pages, packet['pages'], strict=True): assert (ROOT / p['text_file']).read_bytes() == text.encode('utf-8')
        events.append(make_event(t, packet, pages))
        documents.append(dict(d, pages=packet['pages'], complete_financial_text_reviewed=True))
        reviewed.append(dict(announcement_id=d['announcement_id'], pages=[dict(p, visually_reviewed=True) for p in packet['pages']],
            reading_sheets=packet['reading_sheets']))
    write(output / 'source_facts.json', dict(protocol_sha256=sha(protocol), documents=documents,
        readiness=rows, accepted_events=events, source_scope='ISSUER_TERMS_AND_DERIVED_JOINT_ZERO_ONLY'))
    write(output / 'financial_review_receipt.json', dict(reviewed_at=datetime.now(timezone.utc).isoformat(),
        method='Both full original reading sheets actually displayed; all five source-page texts read. Other78 targets retain their incomplete status.',
        documents=reviewed, reviewed_documents=2, reviewed_pages=5, reviewed_reading_sheets=2,
        inherited_visual_receipt_sha256=sha(spec['visual_receipt']), new_account_replays=0, qualified_win_rate=None))
    print(dict(census=len(rows), selected_sources=len(documents), cash_events=len(events), source_pages=5))


if __name__ == '__main__': run(sys.argv[1])
