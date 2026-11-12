"""Freeze literal v40 implementation dates and terms; no new action adapter."""
from datetime import datetime, timezone
import json

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v40'


def record():
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']: d for d in docs}

    def cite(ident, page, quote):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        positions = [i for i,c in enumerate(raw) if not c.isspace()]
        text, needle = ''.join(raw[i] for i in positions), ''.join(quote.split())
        assert text.count(needle)==1, (ident,page,needle)
        start = text.index(needle)
        a,b = positions[start], positions[start+len(needle)-1]+1
        return dict(announcement_id=ident,source_file=d['source_file'],source_sha256=d['source_sha256'],
                    page=page,start=a,end=b,quote=raw[a:b])

    def field(value, evidence=()):
        return dict(value=value,status='SOURCE_VERIFIED_ISSUER_ONLY' if value is not None else 'UNKNOWN',evidence=list(evidence))

    events = []
    for symbol,ident,r,x,p,cash,net in [
        ('sh600433','62366695','2013-04-19','2013-04-22','2013-04-26','0.12','0.114'),
        ('sz002272','62518870','2013-05-30','2013-05-31','2013-05-31','0.015','0.01425'),
        ('sz002292','62352597','2013-04-17','2013-04-18','2013-04-18','0.05','0.0475')]:
        if symbol=='sh600433':
            record_refs=[cite(ident,1,'股权登记日：2013年4月19日')]
            ex_refs=[cite(ident,1,'除权（除息）日：2013年4月22日')]
            pay_refs=[cite(ident,1,'现金红利发放日：2013年4月26日')]
            cash_refs=[cite(ident,1,'扣税前每股派送现金红利0.12元')]
            tax_refs=[cite(ident,2,'扣税后实际派发现金红利为每股人民币0.114元。')]
            tax_refs += [cite(ident,2,'实际税率为'+v+'%') for v in ['20','10','5']]
        elif symbol=='sz002272':
            record_refs=[cite(ident,1,'本次权益分派股权登记日为：2013年5月30日')]
            ex_refs=[cite(ident,1,'除权除息日为：2013年5月31日。')]
            pay_refs=[cite(ident,2,'现金红利将于2013年5月31日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派0.15元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派0.1425元'),cite(ident,1,'每10股补缴税款0.0225元'),cite(ident,1,'每10股补缴税款0.0075元')]
        else:
            record_refs=[cite(ident,1,'本次权益分派股权登记日为：2013年04月17日')]
            ex_refs=[cite(ident,1,'除权除息日为：2013年04月18日。')]
            pay_refs=[cite(ident,2,'现金红利将于2013年4月18日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派0.500000元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派0.475000元'),cite(ident,1,'每10股补缴税款0.075000元'),cite(ident,1,'每10股补缴税款0.025000元')]
        fields=dict(record_date=field(r,record_refs),ex_date=field(x,ex_refs),cash_pay_date_announced=field(p,pay_refs),
            gross_cash_per_share=field(cash,cash_refs),bonus_per_share=field(None),transfer_per_share=field(None),
            share_credit_date_announced=field(None),first_trading_date_announced=field(None))
        supplemental=[]
        if symbol=='sh600433':
            fields['transfer_per_share']=field('1',[cite(ident,1,'每股转增1股')])
            fields['first_trading_date_announced']=field('2013-04-23',[cite(ident,1,'新增无限售条件流通股份上市日：2013年4月23日')])
            supplemental=[cite(ident,4,'按照中登上海分公司的有关规定，将所分派股份直接记入股东账户。')]
        elif symbol=='sz002292':
            fields['transfer_per_share']=field('0.5',[cite(ident,1,'以资本公积金向全体股东每10股转增5.000000股。')])
            fields['share_credit_date_announced']=field('2013-04-18',[cite(ident,2,'本次所转股于2013年4月18日直接记入股东证券账户。')])
            fields['first_trading_date_announced']=field('2013-04-18',[cite(ident,2,'本次所送（转）的无限售流通股的起始交易日为2013年4月18日。')])
            supplemental=[cite(ident,1,'分红前本公司总股本为409,600,000股，分红后总股本增至614,400,000股。')]
        short,medium={'sh600433':(None,None),'sz002272':('0.00225','0.00075'),'sz002292':('0.0075','0.0025')}[symbol]
        events.append(dict(symbol=symbol,ex_date=x,announcement_date=lookup[ident]['published_date'],implementation_source_id=ident,
            fields=fields,tax_terms=dict(announced_initial_net_cash_per_share=net,
                announced_short_supplement_per_old_share=short,announced_medium_supplement_per_old_share=medium,evidence=tax_refs,
                account_deduction_verified=False,new_share_tax_acquisition_rule='UNKNOWN'),
            supplemental_evidence=supplemental,primary_dates_verified=True,issuer_terms_complete=False,cash_adapter_ready=False,
            mixed_adapter_ready=False,missing_zero_ratios_preserved=True,execution_fields_this_phase=['record_date','ex_date']))
    visual=[]
    for d in docs:
        for p in d['pages']:
            file=ROOT/'data_research/asr_v40/render'/f'{d["announcement_id"]}-{p["page"]}.png'
            assert file.exists()
            visual.append(dict(id=d['announcement_id'],page=p['page'],file=str(file.relative_to(ROOT)),sha256=sha(file),
                source_file=d['source_file'],source_sha256=d['source_sha256']))
    write_new(PUB/'visual_manifest.json',visual)
    write_new(PUB/'source_review.json',dict(phase='v40-primary-implementation-review',reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Same agent, full textual and rendered-page review',events=events,
        documents=[dict(announcement_id=d['announcement_id'],source_file=d['source_file'],source_sha256=d['source_sha256'],
            published_date=d['published_date'],title=d['title'],pages=len(d['pages']),all_pages_text_and_visual_reviewed=True) for d in docs],
        pages_reviewed=len(visual),documents_reviewed=len(docs),visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        no_new_adapter=True,qualified_win_rate=None,new_pnl_computed=False))


if __name__=='__main__':
    record()
