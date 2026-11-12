"""Freeze literal v39 implementation dates and terms; no new action adapter."""
from datetime import datetime, timezone
import json

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v39'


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
        ('sz002151','62351667','2013-04-17','2013-04-18','2013-04-18','0.05','0.0475'),
        ('sh600521','62345183','2013-04-16','2013-04-17','2013-04-22','0.2','0.19'),
        ('sz000901','62502660','2013-05-23','2013-05-24','2013-05-24','0.02','0.019')]:
        if symbol=='sz002151':
            record_refs=[cite(ident,1,'本次权益分派股权登记日为：2013年4月17日，')]
            ex_refs=[cite(ident,1,'除权除息日为：2013年4'),cite(ident,2,'月18日。')]
            pay_refs=[cite(ident,2,'现金红利将于2013年4月18日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派0.50元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派0.475元'),cite(ident,1,'每10股补缴税款0.075元'),cite(ident,1,'每10股补缴税款0.025元')]
        elif symbol=='sh600521':
            record_refs=[cite(ident,1,'股权登记日：2013年4月16日')]
            ex_refs=[cite(ident,1,'除权（除息）日：2013年4月17日')]
            pay_refs=[cite(ident,1,'现金红利发放日：2013年4月22日')]
            cash_refs=[cite(ident,1,'扣税前每股现金红利：人民币0.2元')]
            tax_refs=[cite(ident,2,'实际派发现金红利暂按每股人民币0.19元发放。')]
            tax_refs += [cite(ident,2,'实际税负为'+v+'%') for v in ['20','10','5']]
        else:
            record_refs=[cite(ident,2,'股权登记日为：2013年5月23日')]
            ex_refs=[cite(ident,2,'除息日为：2013年5月24日')]
            pay_refs=[cite(ident,2,'现金红利将于2013年5月24日通过股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
            cash_refs=[cite(ident,1,'每10股派0.2元人民币现金')]
            tax_refs=[cite(ident,1,'先按每10股派0.19元'),cite(ident,2,'每10股补缴税款0.03元'),cite(ident,2,'每10股补缴税款0.01元')]
        fields=dict(record_date=field(r,record_refs),ex_date=field(x,ex_refs),cash_pay_date_announced=field(p,pay_refs),
            gross_cash_per_share=field(cash,cash_refs),bonus_per_share=field(None),transfer_per_share=field(None),
            share_credit_date_announced=field(None),first_trading_date_announced=field(None))
        supplemental=[]
        if symbol=='sz002151':
            fields['transfer_per_share']=field('0',[cite(ident,1,'因2012年度不进行资本公积金转增股本')])
            supplemental=[cite(ident,1,'分红后本公司总股本保持不变')]
        elif symbol=='sh600521':
            fields['transfer_per_share']=field('0.3',[cite(ident,1,'每股转增0.3股')])
            fields['first_trading_date_announced']=field('2013-04-18',[cite(ident,1,'新增无限售条件流通股份上市日：2013年4月18日')])
            supplemental=[cite(ident,3,'新增股份于股权登记日后两天自动计入投资者账户。'),
                cite(ident,1,'其中股东杜军先生（持有公司股份总数378000股）、郭晓迪先生（持有公司股份总数126000股）放弃公司2012年度分配及公积金转增股本方案。')]
        else:
            supplemental=[cite(ident,2,'本次权益分派方案实施后公司股本未发生变动。')]
        short,medium={'sz002151':('0.0075','0.0025'),'sh600521':(None,None),'sz000901':('0.003','0.001')}[symbol]
        events.append(dict(symbol=symbol,ex_date=x,announcement_date=lookup[ident]['published_date'],implementation_source_id=ident,
            fields=fields,tax_terms=dict(announced_initial_net_cash_per_share=net,
                announced_short_supplement_per_old_share=short,announced_medium_supplement_per_old_share=medium,evidence=tax_refs,
                account_deduction_verified=False,new_share_tax_acquisition_rule='UNKNOWN'),
            supplemental_evidence=supplemental,primary_dates_verified=True,issuer_terms_complete=False,cash_adapter_ready=False,
            mixed_adapter_ready=False,missing_zero_ratios_preserved=True,execution_fields_this_phase=['record_date','ex_date']))
    visual=[]
    for d in docs:
        for p in d['pages']:
            file=ROOT/'data_research/asr_v39/render'/f'{d["announcement_id"]}-{p["page"]}.png'
            assert file.exists()
            visual.append(dict(id=d['announcement_id'],page=p['page'],file=str(file.relative_to(ROOT)),sha256=sha(file),
                source_file=d['source_file'],source_sha256=d['source_sha256']))
    write_new(PUB/'visual_manifest.json',visual)
    write_new(PUB/'source_review.json',dict(phase='v39-primary-implementation-review',reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Same agent, full textual and rendered-page review',events=events,
        documents=[dict(announcement_id=d['announcement_id'],source_file=d['source_file'],source_sha256=d['source_sha256'],
            published_date=d['published_date'],title=d['title'],pages=len(d['pages']),all_pages_text_and_visual_reviewed=True) for d in docs],
        pages_reviewed=len(visual),documents_reviewed=len(docs),visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        no_new_adapter=True,qualified_win_rate=None,new_pnl_computed=False))


if __name__=='__main__':
    record()
