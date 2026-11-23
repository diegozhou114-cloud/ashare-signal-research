"""Verify modern pure cash terms from matching proposal, vote and implementation."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import subprocess
import sys

from pypdf import PdfReader
from verify_great_wall_cash_v148 import ROOT, match, read, sha

AMOUNT=r'([0-9.]+)'
NUMBER=r'([0-9,]+)'
CASH=r'向全体股东(?:按)?每10股派'+AMOUNT+r'元人民币现金'
TAX=r'持股1个月（含1个月）以内，每10股补缴税款'+AMOUNT+r'元；持股1个月以上至1年（含1年）的，每10股补缴税款'+AMOUNT+r'元'
RULES={
 'sz002001':dict(proposal='1216489608',decision='1216864896',vote_page=3,
  plan=r'剔除已回购股份17,485,676股后的'+NUMBER+r'股为基数【注】，向全体股东每10股派发现金红利'+AMOUNT+
       r'元（含税），送红股0股（含税），不以资本公积金转增股本',
  vote=r'5、审议通过《2022年度利润分配预案》表决结果：同意1,636,079,635股',
  cash_page=2,tax_page=2,pay_page=3,
  implementation=r'总股本剔除已回购股份17,485,676股后的'+NUMBER+r'股为基数，'+CASH,
  confirmation=r'本次实施的分配方案与2022年年度股东大会审议通过的分配方案及其调整原则一致',confirmation_page=2),
 'sz000895':dict(proposal='1217541162',decision='1217735954',vote_page=2,
  plan=r'以公司现有总股本'+NUMBER+r'股为基数，向全体股东按每10股派发现金红利'+AMOUNT+
       r'元\(含税\)，共计派发现金红利2,598,495,909\.75元，不送红股，也不进行资本公积金转增',
  vote=r'1\.00《公司2023年半年度利润分配预案》同意2,564,642,100股',
  cash_page=1,tax_page=2,pay_page=2,
  implementation=r'以公司现有总股本'+NUMBER+r'股为基数，'+CASH,
  confirmation=r'本次实施的权益分派方案与公司2023年第一次临时股东大会审议通过的分派方案一致',confirmation_page=1)
}


def run(protocol):
    spec = read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered modern cash source audit')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed original source '+name)
    date_source=read(spec['date_source'])
    assert date_source['status']=='PASS_V171_SIX_EXACT_ARCHIVED_RECORD_DATES'
    packet=read(spec['collection'])
    assert packet['protocol_sha256']==sha(spec['collection_protocol'])
    proposals={d['announcement_id']:d for d in read(spec['collection_protocol'])['documents']}
    receipts={d['announcement_id']:d for d in packet['results']}
    events=[]
    for action in date_source['verified_date_events']:
        symbol=action['symbol']
        if symbol not in RULES:
            continue
        rules=RULES[symbol]
        original=action['primary_source_file']
        assert sha(original)==action['primary_source_sha256']
        sources={'implementation':original}
        for role in ('proposal','decision'):
            ref=rules[role]
            row=receipts[ref]
            assert row['ok'] and row['url']==proposals[ref]['url'] and proposals[ref]['symbol']==symbol
            sources[role]=row['response']['file']
            assert sha(sources[role])==row['response']['sha256']
        data={role:[p.extract_text() or '' for p in PdfReader(ROOT/path).pages] for role,path in sources.items()}
        refs={}
        def bind(key,role,page,pattern):
            span,result=match(data[role][page-1],pattern)
            refs[key]=dict(role=role,source_file=sources[role],page=page,**span)
            return result
        for role in sources:
            bind(role+'_identity',role,1,r'(?:证券|股票)代码[:：]?'+symbol[2:])
        proposed_base, proposed_cash=bind('proposed_cash_and_zero_shares','proposal',1,rules['plan']).groups()
        bind('vote_approval','decision',rules['vote_page'],rules['vote'])
        if symbol=='sz000895':
            bind('vote_threshold_passed','decision',3,r'该议案经出席本次股东大会有效表决权股份总数的2/3以上同意获得通过')
        bind('implemented_as_approved','implementation',rules['confirmation_page'],rules['confirmation'])
        actual_base,actual_cash=bind('implemented_cash','implementation',rules['cash_page'],rules['implementation']).groups()
        short,medium=bind('individual_fifo_supplements','implementation',rules['tax_page'],TAX).groups()
        # Eligibility is anchored in the ordinary domestic individual paragraph.
        bind('individual_initial_withholding','implementation',2,
          r'持有首发后限售股、股权激励限售股及无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税')
        year, month, day = map(int,action['ex_date'].split('-'))
        bind('cash_payment','implementation',rules['pay_page'],
          rf'委托中国结算深圳分公司代派的(?:A股股东)?现金红利将于{year}年{month}月{day}日通过股东托管证券公司')
        gross,short,medium=(D(v)/10 for v in (actual_cash,short,medium))
        assert proposed_base==actual_base and D(proposed_cash)/10==gross>0
        assert (short,medium)==(gross*D('.20'),gross*D('.10'))
        events.append(dict(event_id='v176_'+symbol+'_'+action['ex_date'],symbol=symbol,announcement_id=action['primary_announcement_id'],
            announcement_date=action['primary_announcement_date'],record_date=action['record_date'],ex_date=action['ex_date'],
            pay_date=action['ex_date'],cash_per_share=str(gross),announced_net_cash_per_share=str(gross),
            announced_short_supplement_per_old_share=str(short),announced_medium_supplement_per_old_share=str(medium),
            bonus_per_share='0',transfer_per_share='0',approved_basis_shares=int(actual_base.replace(',','')),
            investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',market_scope='A_SHARE',tax_regime='modern',
            primary_verified=True,tax_conflict=False,source_file=original,primary_sha256=sha(original),
            complete_evidence_latest_publication=action['primary_announcement_date'],field_evidence=refs,
            literal_zero_components=True,retrospective_settlement_only=True,full_PIT_certified=False,
            actual_cash_credit_verified=False,actual_tax_debit_verified=False,original_signal_pit_available=False,
            share_credit_clock_applicable=False,new_share_trading_clock_applicable=False))
    assert {e['symbol'] for e in events}==set(RULES)
    out=ROOT/spec['output'];out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as stream:
        json.dump(dict(status='PASS_V176_TWO_ADOPTED_LITERAL_ZERO_MODERN_CASH_EVENTS',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),accepted_events=events,other_terms_unknown=['sz000797','sz000537','sz002267'],
            qualified_win_rate=None),stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')
    print([(e['symbol'],e['cash_per_share'],e['pay_date']) for e in events])


if __name__=='__main__':
    run(sys.argv[1])
