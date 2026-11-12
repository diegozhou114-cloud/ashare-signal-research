"""Freeze literal v37 issuer terms; absent share/tax fields stay unknown."""
from datetime import datetime, timezone
import json

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v37'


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
        offset = normalized.index(needle)
        start, end = positions[offset], positions[offset+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=start, end=end, quote=raw[start:end])

    def field(value, evidence):
        return dict(value=value, status='SOURCE_VERIFIED_ISSUER_ONLY' if value is not None else 'UNKNOWN', evidence=evidence)

    definitions = [
        ('sz002433', '62271146', '2013-04-01', '2013-04-02', '0.065', '0.05175', '0.03975', '0.01325',
         '向全体股东每10股送红股2股，派0.65元人民币现金', '先按每10股派现金0.5175元'),
        ('sz002361', '62334659', '2013-04-15', '2013-04-16', '0.2', '0.18', '0.06', '0.02',
         '向全体股东每10股，送红股2股，派2.00元人民币现金', '先按每10股派1.80元'),
        ('sh600157', '62334960', '2013-04-12', '2013-04-15', '0.30', '0.285', None, None,
         '3.00元（含税），扣税后每10股派发现金红利2.85元', '公司先按5%的税率代扣所得税后进行发放'),
        ('sz002484', '62464892', '2013-05-13', '2013-05-14', '0.05', '0.0475', '0.0075', '0.0025',
         '向全体股东每10股派0.500000元人民币现金', '先按每10股派0.475000元'),
    ]
    events = []
    for symbol, ident, r, x, cash, net, short, medium, cash_quote, net_quote in definitions:
        d = lookup[ident]
        date_quotes = {
            'sz002433': ('本次权益分派股权登记日为：2013年4月1日；', '除权除息日为：2013年4月2日。'),
            'sz002361': ('本次权益分派股权登记日为：2013年4月15日，', '除权除息日为：2013年4月16日。'),
            'sh600157': ('股权登记日2013年4月12日', '除息日：2013年4月15日'),
            'sz002484': ('本次权益分派股权登记日为：2013年5月13日，', '除权除息日为：2013年5月14日。'),
        }
        fields = dict(record_date=field(r, [cite(ident, 1, date_quotes[symbol][0])]),
            ex_date=field(x, [cite(ident, 1, date_quotes[symbol][1])]),
            gross_cash_per_share=field(cash, [cite(ident, 2 if symbol == 'sh600157' else 1, cash_quote)]),
            bonus_per_share=field(None, []), transfer_per_share=field(None, []),
            share_credit_date_announced=field(None, []), first_trading_date_announced=field(None, []))
        pay = '2013-04-18' if symbol == 'sh600157' else x
        pay_quotes = {
            'sz002433': '现金红利将于2013年4月2日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。',
            'sz002361': '代派的股息将于2013年4月16日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。',
            'sh600157': '现金红利发放日2013年4月18日',
            'sz002484': '现金红利将于2013年5月14日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。',
        }
        fields['cash_pay_date_announced'] = field(pay, [cite(ident, 2, pay_quotes[symbol])])
        tax = dict(announced_initial_net_cash_per_share=net,
            announced_short_supplement_per_old_share=short, announced_medium_supplement_per_old_share=medium,
            evidence=[cite(ident, 2 if symbol == 'sh600157' else 1, net_quote)],
            account_deduction_verified=False, nominal_value_cny=None, capital_transfer_tax_status='UNKNOWN',
            new_share_tax_acquisition_rule='UNKNOWN')
        if short is not None:
            per10 = {'sz002433': ('0.3975', '0.1325'), 'sz002361': ('0.6', '0.2'), 'sz002484': ('0.075000', '0.025000')}[symbol]
            tax['evidence'] += [cite(ident, 1, '每10股补缴税款'+v+'元') for v in per10]
        else:
            tax['evidence'] += [cite(ident, 2, '实际税率为20%'), cite(ident, 2, '实际税率为10%'), cite(ident, 2, '实际税率为5%')]
        event = dict(symbol=symbol, ex_date=x, announcement_date=d['published_date'], implementation_source_id=ident,
            fields=fields, tax_terms=tax, primary_dates_verified=True, issuer_terms_complete=False,
            cash_adapter_ready=False, missing_zero_ratios_preserved=True, execution_fields_this_phase=['record_date', 'ex_date'])
        if symbol in ('sz002433', 'sz002361'):
            fields['bonus_per_share'] = field('0.2', [cite(ident, 1, '每10股送红股2股' if symbol == 'sz002433' else '每10股，送红股2股')])
            fields['transfer_per_share'] = field('0.8', [cite(ident, 1, '以资本公积金向全体股东每10股转增8股。')])
            fields['share_credit_date_announced'] = field(x, [cite(ident, 2, '本次所送（转）股于'+('2013年4月2日' if symbol == 'sz002433' else '2013年4月16日')+'直接记入股东证券账户')])
            fields['first_trading_date_announced'] = field(x, [cite(ident, 2, '本次所送（转）'+('的无限售流通股' if symbol == 'sz002433' else '股的无限售条件流通股')+'的起始交易日为'+('2013年4月2日。' if symbol == 'sz002433' else '2013年4月16日。'))])
            event['allocation_evidence'] = [cite(ident, 2, '按小数点后尾数由大到小排序依次向股东派发1股')]
            event['allocation_is_account_receipt'] = False
        events.append(event)
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    for row in visual:
        assert sha(ROOT/row['file']) == row['sha256']
    write_new(PUB/'source_review.json', dict(phase='v37-primary-implementation-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), reviewer='Same agent, full textual and rendered-page review',
        events=events, documents=[dict(announcement_id=d['announcement_id'], source_file=d['source_file'],
            source_sha256=d['source_sha256'], published_date=d['published_date'], title=d['title'],
            pages=len(d['pages']), all_pages_text_and_visual_reviewed=True) for d in docs],
        excluded_proposals=[dict(announcement_id='62020024', reason='Proposal; cash not yet fixed'),
                           dict(announcement_id='62098350', reason='Proposal cannot control final implementation')],
        pages_reviewed=15, documents_reviewed=6, visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        qualified_win_rate=None, new_pnl_computed=False))


if __name__ == '__main__':
    record()
