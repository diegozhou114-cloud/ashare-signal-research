"""Bind reaching two historical record closes to primary issuer evidence."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for path,digest in spec['frozen_sha256'].items():
        assert sha(path)==digest,path
    docs = spec['documents']
    for symbol in ('sh600100','sz002051'):
        plan = spec['catalogues'][symbol]
        directory = read(plan['catalog'])
        summary = read(plan['collection'])
        assert directory['symbol']==symbol and directory['directory_complete'] and summary['source_stop'] is None
        assert summary['output_sha256'][plan['catalog']]==sha(plan['catalog'])
        ids={r['announcement_id'] for r in directory['rows']}
        relevant = {d['announcement_id'] for d in docs.values() if d['symbol']==symbol}
        assert relevant.issubset(ids)
        assert all('更正' not in r['title'] or r['announcement_id']=='62498737' for r in directory['rows'])
    texts={}
    for role, d in docs.items():
        if 'collection_protocol' in d:
            receipt=read(d['receipt'])
            assert receipt['protocol_sha256']==sha(d['collection_protocol'])
            original,=[r for r in receipt['results'] if r['announcement_id']==d['announcement_id']]
            assert original['ok'] and original['response']['file']==d['file'] and original['response']['sha256']==sha(d['file'])
        else:
            original,=[r for r in read(d['receipt']) if r['announcement_id']==d['announcement_id']]
            assert original['download_ok'] and original['symbol']==d['symbol'] and original['file']==d['file']
            assert original['sha256']==sha(d['file'])
        catalogue=read(spec['catalogues'][d['symbol']]['catalog'])
        row,=[r for r in catalogue['rows'] if r['announcement_id']==d['announcement_id']]
        assert original['url']==row['url'] and row['published_date']==d['published_date']
        texts[role]=[p.extract_text() or '' for p in PdfReader(ROOT/d['file']).pages]
    refs={}
    def bind(key, role, page, expression):
        ref,m=match(texts[role][page-1],expression)
        refs[key]=dict(announcement_id=docs[role]['announcement_id'],page=page,**ref)
        return m
    bind('meeting_approval','approval',2,r'六、审议通过了《关于2012年利润分配和资本公积不转增股本的预案》')
    bind('correction_scope','correction',1,r'第十三项议案名称出现错误')
    bind('correction_guarantee','correction',1,r'关于在公司担保总额超过净资产50%后，公司为下属子公司担保的议案')
    bind('tongfang_identity','tongfang',1,r'证券代码：600100证券简称：同方股份公告编号：临2013-025')
    bind('tongfang_record','tongfang',3,r'截止2013年6月21日（A股股权登记日）下午上海证券交易所收市后')
    bind('tongfang_ex','tongfang',3,r'除息日：2013年6月24日')
    bind('tongfang_pay','tongfang',3,r'现金红利发放日2013年6月28日')
    bind('tongfang_zero','tongfang',2,r'本次不实施公积金转增股本方案。本次派息后公司总股本未发生变化。')
    base,cash,total=bind('tongfang_cash','tongfang',2,
        r'总股本([0-9,]+)股为基数，向全体股东每10股派发现金红利([0-9.]+)元（含税），共计派发股利([0-9,.]+)元').groups()
    rate,net=bind('tongfang_tax','tongfang',2,r'先按([0-9]+)%税率代扣个人所得税，实际每股派发现金红利为人民币([0-9.]+)元').groups()
    bind('tongfang_scope','tongfang',2,r'对于无限售条件流通股自然人股东和证券投资基金')
    bind('tongfang_tiers','tongfang',2,
        r'实际税负为20%；持股期限在1个月以上至1年（含1年）的，实际税负为10%；持股期限超过1年的，实际税负为5%')
    bind('camce_identity','camce',1,r'证券代码：002051证券简称：中工国际公告编号：2013－031')
    bind('camce_record','camce',2,
        r'本次权益分派股权登记日为：2013年6月24日，除权除息日为：2013年6月25日')
    bind('camce_eligibility','camce',2,r'本次分派对象为：截止2013年6月24日下午深圳证券交易所收市后')
    assert all(term not in ''.join(texts['tongfang']) for term in ('送股','送红','配股','注销','减资','抵销','抵消'))
    gross = D(cash)/10
    assert gross*int(base.replace(',',''))==D(total.replace(',',''))
    assert rate=='5' and D(net)==gross*D('.95')
    tax = read(spec['tax_evidence'])
    daily_net = tax['csdc_daily_net_rule']
    assert 'FIFO' in daily_net['rule'] and sha(daily_net['file'])==daily_net['sha256']
    dates=[]
    for role,record_date,ex_date in [('tongfang','2013-06-21','2013-06-24'),('camce','2013-06-24','2013-06-25')]:
        doc=docs[role]
        assert doc['published_date'] <= record_date < ex_date
        dates.append(dict(event_key=doc['symbol']+':'+ex_date,symbol=doc['symbol'],record_date=record_date,ex_date=ex_date,
            primary_announcement_id=doc['announcement_id'],primary_source_file=doc['file'],primary_source_sha256=sha(doc['file'])))
    cash_event=dict(event_id='v160_sh600100_2013-06-24',symbol='sh600100',announcement_id='62590110',
        announcement_date='2013-06-18',record_date='2013-06-21',ex_date='2013-06-24',pay_date='2013-06-28',
        cash_per_share=str(gross),announced_net_cash_per_share=net,announced_short_supplement_per_old_share=str(gross*D('.15')),
        announced_medium_supplement_per_old_share=str(gross*D('.05')),bonus_per_share='0',transfer_per_share='0',
        tax_regime='legacy',market_scope='A_SHARE',investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',
        primary_verified=True,tax_conflict=False,source_file=docs['tongfang']['file'],primary_sha256=sha(docs['tongfang']['file']),
        actual_cash_credit_verified=False,actual_tax_debit_verified=False,full_PIT_certified=False,
        share_credit_clock_applicable=False,new_share_trading_clock_applicable=False,
        retrospective_settlement_only=True,field_evidence={k:v for k,v in refs.items() if not k.startswith('camce_')})
    out=ROOT/spec['output']
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as f:
        json.dump(dict(status='PASS_V160_TWO_RECORD_DATES_AND_TONGFANG_CASH',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),verified_date_events=dates,accepted_events=[cash_event],
            date_only_symbols=['sz002051'],source_refs=refs,qualified_win_rate=None),f,indent=2,ensure_ascii=False,allow_nan=False)
        f.write('\n')
    print('Verified Tongfang cash and both exact dates',[(e['symbol'],e['record_date']) for e in dates])


if __name__=='__main__':
    run(sys.argv[1])
