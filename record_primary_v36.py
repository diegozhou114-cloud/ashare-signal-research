"""Transcribe reviewed issuer clauses; unknown share ratios never become zero."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v36'


def record():
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']: d for d in docs}

    def cite(ident, page, quote):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        positions = [i for i, c in enumerate(raw) if not c.isspace()]
        normalized = ''.join(raw[i] for i in positions)
        needle = ''.join(quote.split())
        assert normalized.count(needle) == 1, (ident, page, needle)
        offset = normalized.index(needle)
        start, end = positions[offset], positions[offset+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=start, end=end, quote=raw[start:end])

    def field(value, evidence):
        return dict(value=value, status='SOURCE_VERIFIED_ISSUER_ONLY' if value is not None else 'UNKNOWN', evidence=evidence)

    definitions = [
        dict(symbol='sz002269', ident='62270650', record='2013-03-29', ex='2013-04-01', cash='7.500000',
            net='7.125000', short='1.125000', medium='0.375000',
            cash_quote='向全体股东每10股派7.500000元人民币现金（含税；',
            date_page=1, record_quote='股权登记日：2013年3月29日；', ex_quote='除权除息日：2013年4月1日。',
            pay_page=2, pay_quote='现金红利将于2013年4月1日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。'),
        dict(symbol='sz002137', ident='62420911', record='2013-05-03', ex='2013-05-06', cash='0.2',
            net='0.19', short='0.03', medium='0.01',
            cash_quote='向全体股东每10股派0.2元人民币现金（含税；',
            date_page=1, record_quote='本次权益分派股权登记日为：2013年5月3日；', ex_quote='除权除息日为：2013年5月6日；',
            pay_page=2, pay_quote='现金红利发放日：2013年5月6日；'),
        dict(symbol='sz002492', ident='62210280', record='2013-03-21', ex='2013-03-22', cash='1.500000',
            net='1.425000', short='0.225000', medium='0.075000',
            cash_quote='向全体股东每10股派1.500000元人民币现金（含税；',
            date_page=2, record_quote='本次权益分派股权登记日：2013年3月21日，', ex_quote='除权除息日为：2013年3月22日。',
            pay_page=2, pay_quote='现金红利将于2013年3月22日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。'),
    ]
    events = []
    for r in definitions:
        ident = r['ident']
        d = lookup[ident]
        fields = dict(record_date=field(r['record'], [cite(ident, r['date_page'], r['record_quote'])]),
            ex_date=field(r['ex'], [cite(ident, r['date_page'], r['ex_quote'])]),
            gross_cash_per_share=field(str(Decimal(r['cash'])/10), [cite(ident, 1, r['cash_quote'])]),
            bonus_per_share=field(None, []), transfer_per_share=field(None, []),
            cash_pay_date_announced=field(r['ex'], [cite(ident, r['pay_page'], r['pay_quote'])]),
            share_credit_date_announced=field(None, []), first_trading_date_announced=field(None, []))
        if r['symbol'] == 'sz002137':
            fields['transfer_per_share'] = field('0.35', [cite(ident, 1, '以资本公积金向全体股东每10股转增3.5股。')])
            fields['share_credit_date_announced'] = field(r['ex'], [cite(ident, 2, '本次所转股于2013年5月6日直接记入股东证券账户。')])
            fields['first_trading_date_announced'] = field(r['ex'], [cite(ident, 2, '本次所转的无限售流通股的起始交易日为2013年5月6日。')])
        tax = dict(announced_initial_net_cash_per_share=str(Decimal(r['net'])/10),
            announced_short_supplement_per_old_share=str(Decimal(r['short'])/10),
            announced_medium_supplement_per_old_share=str(Decimal(r['medium'])/10),
            evidence=[cite(ident, 1, '先按每10股派'+r['net']+'元')],
            account_deduction_verified=False, capital_transfer_tax_status='UNKNOWN', final_statutory_rates_certified_this_phase=False)
        # Supplement sentences straddle pages for恒基达鑫; retain complete pages,
        # literal coefficients and exact separate quote references.
        supplement_page = 2 if r['symbol'] == 'sz002492' else 1
        tax['evidence'].append(cite(ident, supplement_page, '每10股补缴税款'+r['short']+'元'))
        tax['evidence'].append(cite(ident, supplement_page, '每10股补缴税款'+r['medium']+'元'))
        event = dict(symbol=r['symbol'], ex_date=r['ex'], announcement_date=d['published_date'],
            implementation_source_id=ident, fields=fields, tax_terms=tax,
            primary_dates_verified=True, issuer_terms_complete=False, cash_adapter_ready=False,
            missing_zero_ratios_preserved=True, execution_fields_this_phase=['record_date', 'ex_date'],
            notes='Source date certainty applies to settlement only; no retrospective buy eligibility filter')
        if r['symbol'] == 'sz002137':
            event['allocation_evidence'] = [cite(ident, 2, '在转股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时则在尾数相同者中由系统随机排序派发），直至实际转股总数与本次转股总数一致。')]
            event['excluded_roles'] = [dict(announcement_id='62487703', page=1,
                reason='The explicit no-transfer/no-bonus clause describes2011 distribution, not2012; never use it as this event zero ratios'),
                dict(announcement_id='62487703', page=2, reason='Issuance floor3.99 and new placement limit are not dividend cash or portfolio credits'),
                dict(announcement_id=ident, page=3, reason='Capital table subtotal contains apparent typographical inconsistency; account allocation not inferred from totals')]
        events.append(event)
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    for row in visual:
        assert sha(ROOT/row['file']) == row['sha256']
    review = dict(phase='v36-first-interruption-source-review', reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Same agent, textual and full rendered-page review; no external reviewer', events=events,
        documents=[dict(announcement_id=d['announcement_id'], source_file=d['source_file'], source_sha256=d['source_sha256'],
            published_date=d['published_date'], title=d['title'], pages=len(d['pages']), all_pages_text_and_visual_reviewed=True) for d in docs],
        visual_manifest_sha256=sha(PUB/'visual_manifest.json'), pages_reviewed=10, documents_reviewed=4,
        publication_scope='CNINFO metadata publication; board signature date retained in original PDF, never substituted',
        qualified_win_rate=None, new_pnl_computed=False)
    write_new(PUB/'source_review.json', review)


if __name__ == '__main__':
    record()
