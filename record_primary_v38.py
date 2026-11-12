"""Freeze reviewed v38 issuer terms without filling absent zeros or tax ages."""
from datetime import datetime, timezone
import json

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v38'


def record():
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']: d for d in docs}

    def cite(ident, page, quote):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        positions = [i for i, c in enumerate(raw) if not c.isspace()]
        normalized, needle = ''.join(raw[i] for i in positions), ''.join(quote.split())
        assert normalized.count(needle) == 1, (ident, page, needle)
        start = normalized.index(needle)
        a, b = positions[start], positions[start+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=a, end=b, quote=raw[a:b])

    def field(value, evidence=()):
        return dict(value=value, status='SOURCE_VERIFIED_ISSUER_ONLY' if value is not None else 'UNKNOWN', evidence=list(evidence))

    definitions = [
        ('sz002236', '62340535', '2013-04-15', '2013-04-16', '0.16', '0.102', '0.174', '0.058', 2),
        ('sz002018', '62339404', '2013-04-15', '2013-04-16', '0.12', '0.0915', '0.0855', '0.0285', 1),
        ('sh600310', '62487293', '2013-05-17', '2013-05-20', '0.30', '0.285', None, None, 1),
        ('sz002521', '62345058', '2013-04-16', '2013-04-17', '0.30', '0.285', '0.045', '0.015', 2),
    ]
    events = []
    for symbol, ident, r, x, cash, net, short, medium, date_page in definitions:
        d = lookup[ident]
        dates = {
            'sz002236': ('本次权益分派股权登记日为：2013年4月15日，', '除权除息日为：2013年4月16日。'),
            'sz002018': ('本次权益分派股权登记日为：2013年4月15日，', '除权除息日为：2013年4月16日。'),
            'sh600310': ('股权登记日2013年5月17日', '除权（除息）日：2013年5月20日'),
            'sz002521': ('股权登记日为：2013年4月16日。', '除权除息日为：2013年4月17日。'),
        }
        cash_quotes = {'sz002236': '派1.600000元人民币现金', 'sz002018': '派1.200000元人民币现金',
                       'sh600310': '每股税前红利金额人民币0.30元。', 'sz002521': '每10股派3.00元人民币现金'}
        net_quotes = {'sz002236': '先按每10股派1.020000元', 'sz002018': '先按每10股派0.915000元',
                      'sh600310': '实际派发现金红利每股0.285元。', 'sz002521': '先按每10股派2.85元'}
        pay_quotes = {'sz002236': '现金红利将于2013年4月16日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。',
            'sz002018': '现金红利将于2013年4月16日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。',
            'sh600310': '现金红利发放日2013年5月24日',
            'sz002521': '代派的股息将于2013年4月17日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。'}
        fields = dict(record_date=field(r, [cite(ident, date_page, dates[symbol][0])]),
            ex_date=field(x, [cite(ident, date_page, dates[symbol][1])]),
            gross_cash_per_share=field(cash, [cite(ident, 2 if symbol == 'sh600310' else 1, cash_quotes[symbol])]),
            bonus_per_share=field(None), transfer_per_share=field(None),
            share_credit_date_announced=field(None), first_trading_date_announced=field(None),
            cash_pay_date_announced=field('2013-05-24' if symbol == 'sh600310' else x,
                [cite(ident, 1 if symbol == 'sh600310' else 2, pay_quotes[symbol])]))
        tax = dict(announced_initial_net_cash_per_share=net, announced_short_supplement_per_old_share=short,
            announced_medium_supplement_per_old_share=medium,
            evidence=[cite(ident, 2 if symbol == 'sh600310' else 1, net_quotes[symbol])],
            account_deduction_verified=False, nominal_value_cny=None, capital_transfer_tax_status='UNKNOWN',
            new_share_tax_acquisition_rule='UNKNOWN')
        if short is not None:
            values = {'sz002236': ('1.740000', '0.580000'), 'sz002018': ('0.855000', '0.285000'), 'sz002521': ('0.45', '0.15')}[symbol]
            if symbol == 'sz002236':
                tax['evidence'] += [cite(ident, 1, '权益登记日后根据投资者减持股票情况，持股1个月（含1个月）以内，每10股补缴税款1.740000元'),
                    cite(ident, 1, '每10股补缴税款0.580000元；持股超过1年的，不需补缴税款。')]
            else:
                tax['evidence'] += [cite(ident, 2 if symbol == 'sz002521' else 1, '每10股补缴税款'+v+'元') for v in values]
        else:
            tax['evidence'] += [cite(ident, 2, '实际税率为'+v+'%') for v in ['20', '10', '5']]
        if symbol == 'sh600310':
            zero = cite(ident, 1, '本次不送红股，也不实施公积金转增股本。')
            fields['bonus_per_share'] = field('0', [zero])
            fields['transfer_per_share'] = field('0', [zero])
        else:
            if symbol == 'sz002236':
                fields['bonus_per_share'] = field('1', [cite(ident, 1, '每10股送红股10.000000股')])
            if symbol == 'sz002018':
                fields['bonus_per_share'] = field('0.45', [cite(ident, 1, '每10股送红股4.500000股')])
                fields['transfer_per_share'] = field('0.15', [cite(ident, 1, '每10股转增1.500000股。')])
            if symbol == 'sz002521':
                fields['transfer_per_share'] = field('1', [cite(ident, 1, '每10股转增10股。')])
            credit_quote = '本次所转增股于2013年4月17日直接记入股东证券账户。' if symbol == 'sz002521' else '本次所送（转）股于2013年4月16日直接记入股东证券账户。'
            listing_quote = ('本次所转增的无限售流通股的起始交易日为2013年4月17日。' if symbol == 'sz002521' else
                '本次所送（转）的无限售流通股的起始交易日为2013年4月16日。')
            fields['share_credit_date_announced'] = field(x, [cite(ident, 2, credit_quote)])
            fields['first_trading_date_announced'] = field(x, [cite(ident, 3 if symbol == 'sz002521' else 5 if symbol == 'sz002236' else 2, listing_quote)])
        events.append(dict(symbol=symbol, ex_date=x, announcement_date=d['published_date'], implementation_source_id=ident,
            fields=fields, tax_terms=tax, primary_dates_verified=True, issuer_terms_complete=False,
            cash_adapter_ready=symbol == 'sh600310', mixed_adapter_ready=symbol == 'sz002018',
            missing_zero_ratios_preserved=True, allocation_is_account_receipt=False,
            new_share_tax_age_certified=False))
    visual = []
    for d in docs:
        for p in d['pages']:
            file = ROOT/'data_research/asr_v38/render'/f'{d["announcement_id"]}-{p["page"]}.png'
            assert file.exists()
            visual.append(dict(id=d['announcement_id'], page=p['page'], file=str(file.relative_to(ROOT)), sha256=sha(file),
                source_file=d['source_file'], source_sha256=d['source_sha256']))
    write_new(PUB/'visual_manifest.json', visual)
    write_new(PUB/'source_review.json', dict(phase='v38-primary-implementation-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), reviewer='Same agent, full textual and rendered-page review',
        events=events, documents=[dict(announcement_id=d['announcement_id'], source_file=d['source_file'],
            source_sha256=d['source_sha256'], published_date=d['published_date'], title=d['title'],
            pages=len(d['pages']), all_pages_text_and_visual_reviewed=True) for d in docs],
        excluded_documents=[dict(announcement_id=i, reason=r) for i,r in [
            ('62024745', 'Proposal alone cannot certify final zero bonus ratio'),
            ('62211284', 'Proposal alone cannot certify final zero transfer ratio'),
            ('62364108', 'Private-placement price/quantity adjustment, not new dividend implementation')]],
        pages_reviewed=len(visual), documents_reviewed=len(docs), visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        qualified_win_rate=None, new_pnl_computed=False))


if __name__ == '__main__':
    record()
