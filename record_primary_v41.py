"""Freeze literal v41 implementation dates and terms; no new action adapter."""
from datetime import datetime, timezone
import json

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v41'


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
        ('sz002450','62371409','2013-04-22','2013-04-23','2013-04-23','0.075','0.07125'),
        ('sz002287','62518483','2013-05-30','2013-05-31','2013-05-31','0.31','0.2945'),
        ('sh601369','62367001','2013-04-19','2013-04-22','2013-04-26','0.35','0.3325')]:
        if symbol=='sz002450':
            record_refs=[cite(ident,1,'本次权益分派股权登记日为：2013年4月22日')]
            ex_refs=[cite(ident,1,'除权除息日为：2013年4月23日。')]
            pay_refs=[cite(ident,2,'现金红利将于2013年4月23日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派0.750000元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派0.712500元'),cite(ident,1,'每10股补缴税款0.112500元'),cite(ident,1,'每10股补缴税款0.037500元')]
        elif symbol=='sz002287':
            record_refs=[cite(ident,1,'本次权益分派股权登记日为：2013年5月30日')]
            ex_refs=[cite(ident,1,'除权除息日为：2013年5月31日。')]
            pay_refs=[cite(ident,1,'现金红利将于2013年5月'),cite(ident,2,'31日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派3.10元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派2.945元'),cite(ident,1,'每10股补缴税款0.465元'),cite(ident,1,'每10股补缴税款0.155元')]
        else:
            record_refs=[cite(ident,1,'股权登记日：2013年4月19日')]
            ex_refs=[cite(ident,1,'除息日：2013年4月22日')]
            pay_refs=[cite(ident,1,'现金红利发放日：2013年4月26日')]
            cash_refs=[cite(ident,1,'税前每股现金红利0.35元')]
            tax_refs=[cite(ident,2,'实际派发现金红利暂按每股人民币0.3325元')]
            tax_refs += [cite(ident,1,'实际税负为20%'),cite(ident,2,'实际税负为10%'),cite(ident,2,'实际税负为5%')]
        fields=dict(record_date=field(r,record_refs),ex_date=field(x,ex_refs),cash_pay_date_announced=field(p,pay_refs),
            gross_cash_per_share=field(cash,cash_refs),bonus_per_share=field(None),transfer_per_share=field(None),
            share_credit_date_announced=field(None),first_trading_date_announced=field(None))
        supplemental=[]
        if symbol=='sz002450':
            fields['transfer_per_share']=field('0.5',[cite(ident,1,'以资本公积金向全体股东每10股转增5.000000股。')])
            fields['share_credit_date_announced']=field('2013-04-23',[cite(ident,2,'本次所送（转）股于2013年4月23日直接记入股东证券账户。')])
            fields['first_trading_date_announced']=field('2013-04-23',[cite(ident,2,'本次所送（转）的无限售流通股的起始交易日为2013年4月23日。')])
            supplemental=[cite(ident,1,'分红前本公司总股本为623,581,587股，分红后总股本增至935,372,380股。')]
        short,medium={'sz002450':('0.01125','0.00375'),'sz002287':('0.0465','0.0155'),'sh601369':(None,None)}[symbol]
        events.append(dict(symbol=symbol,ex_date=x,announcement_date=lookup[ident]['published_date'],implementation_source_id=ident,
            fields=fields,tax_terms=dict(announced_initial_net_cash_per_share=net,
                announced_short_supplement_per_old_share=short,announced_medium_supplement_per_old_share=medium,evidence=tax_refs,
                account_deduction_verified=False,new_share_tax_acquisition_rule='UNKNOWN'),
            supplemental_evidence=supplemental,primary_dates_verified=True,issuer_terms_complete=False,cash_adapter_ready=False,
            mixed_adapter_ready=False,missing_zero_ratios_preserved=True,execution_fields_this_phase=['record_date','ex_date']))
    visual=[]
    for d in docs:
        for p in d['pages']:
            file=ROOT/'data_research/asr_v41/render'/f'{d["announcement_id"]}-{p["page"]}.png'
            assert file.exists()
            visual.append(dict(id=d['announcement_id'],page=p['page'],file=str(file.relative_to(ROOT)),sha256=sha(file),
                source_file=d['source_file'],source_sha256=d['source_sha256']))
    write_new(PUB/'visual_manifest.json',visual)
    write_new(PUB/'source_review.json',dict(phase='v41-primary-implementation-review',reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Same agent, full textual and rendered-page review',events=events,
        documents=[dict(announcement_id=d['announcement_id'],source_file=d['source_file'],source_sha256=d['source_sha256'],
            published_date=d['published_date'],title=d['title'],pages=len(d['pages']),all_pages_text_and_visual_reviewed=True) for d in docs],
        pages_reviewed=len(visual),documents_reviewed=len(docs),visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        no_new_adapter=True,qualified_win_rate=None,new_pnl_computed=False))


if __name__=='__main__':
    record()
