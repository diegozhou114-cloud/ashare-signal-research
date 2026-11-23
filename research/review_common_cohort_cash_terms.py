"""Read explicit pure cash terms from the batch of issuer implementations."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import re
import subprocess
import sys

from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write
from review_common_cohort_record_dates import PRINTED_DATE, page_text, evidence, iso

AMOUNT = r'(?P<amount>\d+(?:\.\d+)?)'
NO_BONUS = r'不送(?:红股|股)'
NO_TRANSFER = r'不(?:以(?:资本)?公积金?|实施资本公积金?|进行资本公积金?)?转增股本'
ZERO = re.compile(r'(?:'+NO_BONUS+r'[,，、;；](?:亦|也)?'+NO_TRANSFER
    +r'|'+NO_TRANSFER+r'[,，、;；](?:亦|也)?'+NO_BONUS
    +r'|仅进行现金红利分配[,，](?:无送股和转增分配|不(?:涉及)?送股和转增股本|无送转方案'
    +r'|不实施资本公积金转增股本等其[他它]形式的分配方案))')
SH_PAY = re.compile(r'现金红利发放日A股(?P<record>'+PRINTED_DATE+r')[—–-]'
    r'(?P<ex>'+PRINTED_DATE+r')(?P<pay>'+PRINTED_DATE+r')')
SZ_PAY = re.compile(r'A股股东现金红利将于(?P<pay>'+PRINTED_DATE+r')通过股东托管证券公司')
INITIAL = re.compile(r'暂不(?:代扣代缴|代扣|扣缴)(?:个人)?所得税')
APPROVAL = re.compile(r'\d{4}年\d{1,2}月\d{1,2}日(?:召开的?|的)[^。;；]{0,24}股东(?:大会|会)审议通过')
SZ_CASH = re.compile(r'股为基数[,，]向全体股东每10股派(?:发)?(?:现金(?:股利|红利)?|人民币现金)?'
    r'(?:人民币)?'+AMOUNT+r'元(?:人民币现金)?\(含税')
SZ_TAX = re.compile(r'每10股补缴税款(?P<short>[\d.]+)元[;；]持股1个月以上至1年\(含1年\)的[,，]'
    r'每10股补缴税款(?P<medium>[\d.]+)元')
SH_CASH = re.compile(r'A股每股现金红利(?:为)?'+AMOUNT+r'元')
SH_TERMS = re.compile(r'每(?P<unit>10股|股)派发现金红利(?:人民币)?'+AMOUNT+r'元\(含税\)')
SH_TAX = re.compile(r'实际税负为20%[;；]持股1个月以上至1年\(含(?:1|一)年\)的[,，]'
    r'[^。]{0,60}?实际税负为10%')


def verify_event(item):
    file=item['source_file']
    assert sha(file)==item['source_sha256']
    pages=[]
    for page in PdfReader(ROOT/file).pages:
        raw=page.extract_text() or ''
        text,offsets=page_text(raw)
        pages.append((raw,text,offsets))
    refs={}

    def find(label,pattern,predicate=lambda match: True):
        collected=[]
        for number,(raw,normalized,offsets) in enumerate(pages,1):
            for match in pattern.finditer(normalized):
                if predicate(match):
                    collected.append((number,raw,offsets,match))
        if not collected:
            raise ValueError(label)
        page,raw,offsets,first=collected[0]
        refs[label]=dict(source_file=file,source_sha256=item['source_sha256'],**evidence(raw,offsets,page,first))
        return [row[3] for row in collected]

    refs['record_date']=dict(source_file=file,source_sha256=item['source_sha256'],**item['date_spans'][0])
    refs['printed_symbol']=dict(source_file=file,source_sha256=item['source_sha256'],**item['identity'])
    find('explicit_no_share_components',ZERO)
    find('approved_implementation',APPROVAL)
    find('initial_no_individual_withholding',INITIAL)
    if item['symbol'].startswith('sz'):
        amounts={Decimal(r['amount'])/10 for r in find('declared_per_ten_shares',SZ_CASH)}
        if len(amounts)!=1:
            raise ValueError('AMBIGUOUS_CASH_PER_ELIGIBLE_SHARE')
        gross=amounts.pop()
        find('individual_short_medium_tax',SZ_TAX,
             lambda m: Decimal(m['short'])/10==gross*Decimal('.20') and Decimal(m['medium'])/10==gross*Decimal('.10'))
        find('cash_payment_date',SZ_PAY,lambda m:iso(m['pay'])==item['ex_date'])
    else:
        amounts={Decimal(r['amount']) for r in find('headline_a_share_cash',SH_CASH)}
        if len(amounts)!=1:
            raise ValueError('AMBIGUOUS_CASH_PER_ELIGIBLE_SHARE')
        gross=amounts.pop()
        find('implemented_cash_rate',SH_TERMS,
             lambda m: Decimal(m['amount'])/(10 if m['unit']=='10股' else 1)==gross)
        find('individual_short_medium_tax',SH_TAX)
        find('cash_payment_date',SH_PAY,lambda m: (iso(m['record']),iso(m['ex']),iso(m['pay']))
             == (item['record_date'],item['ex_date'],item['ex_date']))
    assert gross>0
    return dict(event_id='v202_'+item['symbol']+'_'+item['ex_date'],symbol=item['symbol'],
        announcement_id=item['announcement_id'],announcement_date=item['announcement_date'],
        record_date=item['record_date'],ex_date=item['ex_date'],pay_date=item['ex_date'],
        cash_per_share=str(gross),bonus_per_share='0',transfer_per_share='0',announced_net_cash_per_share=str(gross),
        announced_short_supplement_per_old_share=str(gross*Decimal('.20')),
        announced_medium_supplement_per_old_share=str(gross*Decimal('.10')),
        primary_verified=True,tax_conflict=False,tax_regime='modern',market_scope='A_SHARE',
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',source_file=file,primary_sha256=item['source_sha256'],
        field_evidence=refs,actual_cash_credit_verified=False,actual_tax_debit_verified=False,
        retrospective_settlement_only=True)


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Changed registered terms review')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed issuer evidence: '+name)
    eligible=set(spec['eligible_event_keys'])
    events, unresolved=[],[]
    for item in read(spec['date_review'])['verified_date_events']:
        if item['event_key'] not in eligible:
            continue
        try:
            if item['record_date']<='2015-09-08':
                raise ValueError('EARLIER_TAX_REGIME')
            events.append(verify_event(item))
        except ValueError as error:
            unresolved.append(dict(event_key=item['event_key'],reason=str(error),source_file=item['source_file']))
    assert len(events)+len(unresolved)==len(eligible)
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=False)
    write(target,dict(status='PASS_EXPLICIT_MODERN_CASH_TERMS_BATCH',protocol_sha256=sha(protocol),
        verified_at=datetime.now(timezone.utc).isoformat(),accepted_events=events,unresolved=unresolved,
        unresolved_reasons=dict(Counter(row['reason'] for row in unresolved)),qualified_win_rate=None))
    print(len(events),'verified cash events',len(unresolved),'held for stronger source evidence')


if __name__=='__main__':
    run(sys.argv[1])
