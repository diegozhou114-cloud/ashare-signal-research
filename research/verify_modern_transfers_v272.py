"""Verify implemented modern cash and premium-share transfer terms."""
from decimal import Decimal
import re
import sys

import pandas as pd
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_archived_record_dates_v267 import date_patterns
from verify_modern_cash_batch_v270 import quote


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    rule = read(spec['tax_proof'])['accepted_events'][0]['field_evidence']['premium_tax_rule']
    assert sha(rule['source_file']) == rule['source_sha256']
    calendar = pd.read_csv(ROOT / spec['calendar'], usecols=['date']).date.tolist()
    events = []
    for item in spec['items']:
        symbol, record, ex = (item[field] for field in ('symbol', 'record_date', 'ex_date'))
        documents = item['documents']
        pages = {role:PdfReader(ROOT / file).pages for role, file in documents.items()}
        evidence = {}

        def capture(name, role, pattern, first=1, last=None):
            match, proof = quote(documents[role], pages[role][first - 1:last], pattern)
            proof['page'] += first - 1
            evidence[name] = proof
            return match

        capture('identity', 'implementation', rf'证券代码:{symbol[2:]}', last=1)
        proposal = capture('adopted_plan_values', 'proposal',
           r'每10股派发现金红利([\d.]+)元\(含税\),送红股0股\(含税\),以资本公积金向全体股东每10股转增([\d.]+)股',
           last=2)
        capture('approved_vote', 'vote', item['vote_pattern'], last=5)
        flesh = capture('implemented_cash', 'implementation',
                        r'每10股(?:派|派息|派发现金红利)([\d.]+)元(?:人民币现金)?\(含税', last=2)
        shares = capture('implemented_transfer', 'implementation', r'每10股转增([\d.]+)股', last=2)
        cash, transfer = Decimal(flesh[1]) / 10, Decimal(shares[1]) / 10
        assert cash == Decimal(proposal[1]) / 10 and transfer == Decimal(proposal[2]) / 10
        record_cn, _ = date_patterns(record)
        ex_cn, _ = date_patterns(ex)
        capture('record_and_ex', 'implementation',
                rf'股权登记日为:{record_cn},除权除息日为:{ex_cn}', first=2, last=3)
        capture('cash_delivery', 'implementation',
                rf'现金红利将于{ex_cn}', first=2, last=3)
        capture('share_delivery', 'implementation',
                rf'本次所(?:转股|送\(转\)股)于{ex_cn}直接记入股东证券账户', first=2, last=3)
        capture('listing', 'implementation', rf'起始交易日为{ex_cn}', first=2, last=3)
        capture('unchanged_approved_terms', 'implementation',
                r'本次实施的(?:权益分派|分配)方案与股东大会审议通过的(?:分派|分配)方案一致')
        short_tax = capture('short_tax', 'implementation', r'每10股补缴税款([\d.]+)元')
        medium = format((cash * 10 * Decimal('.10')).normalize(), 'f')
        capture('medium_tax', 'implementation', rf'每10股补缴税款{re.escape(medium)}0*元')
        assert Decimal(short_tax[1]) == cash * 2
        assert item['base_shares'] + item['added_shares'] == item['post_shares']
        as_text = f'{item["added_shares"]:,}'
        capture('share_capital_reconciliation', 'accounts', item['capital_pattern'],
                first=item['capital_page'], last=item['capital_page'])
        capture('issuance_premium_debit', 'accounts', item['premium_pattern'],
                first=item['premium_page'], last=item['premium_page'])
        assert as_text in evidence['share_capital_reconciliation']['quote']
        assert as_text in evidence['issuance_premium_debit']['quote']
        assert calendar[calendar.index(record) + 1] == ex
        first_sale = calendar[calendar.index(ex) + 1]
        events.append(dict(event_id=f'v272_{symbol}_{ex}', symbol=symbol, announcement_date=item['announced'],
            record_date=record, ex_date=ex, pay_date=ex, credit_date=ex, issuer_listing_date=ex,
            first_trading_date=first_sale, actual_share_credit_time=None,
            cash_per_share=str(cash), bonus_per_share='0', transfer_per_share=str(transfer),
            announced_net_cash_per_share=str(cash), announced_short_supplement_per_old_share=str(cash * Decimal('.20')),
            announced_medium_supplement_per_old_share=str(cash * Decimal('.10')), tax_regime='modern',
            primary_verified=True, tax_conflict=False, literal_mixed_coefficients=True,
            source_file=documents['implementation'], primary_sha256=sha(documents['implementation']),
            field_evidence=evidence, transfer_premium_tax_rule=rule))
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_ADOPTED_MODERN_CASH_AND_PREMIUM_TRANSFER', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=events, qualified_win_rate=None))
    print(output)


if __name__ == '__main__':
    run(sys.argv[1])
