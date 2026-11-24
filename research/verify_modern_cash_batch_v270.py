"""Match candidate cash events to issuer implementation, proposal, and vote."""
from datetime import date
from decimal import Decimal
import re
import sys
import unicodedata

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_archived_record_dates_v267 import date_patterns


def quote(file, pages, pattern):
    for index, page in enumerate(pages, 1):
        body = page.extract_text()
        mapped = [(normalized, offset) for offset, character in enumerate(body)
                  for normalized in unicodedata.normalize('NFKC', character) if not normalized.isspace()]
        text = ''.join(character for character, _ in mapped)
        match = re.search(pattern, text)
        if match:
            start, stop = mapped[match.start()][1], mapped[match.end() - 1][1] + 1
            return match, dict(source_file=file, source_sha256=sha(file), page=index,
                               start=start, end=stop, quote=body[start:stop])
    raise ValueError(f'Missing clause {pattern} in {file}')


def event(item, fiscal):
    symbol, record, ex = (item[field] for field in ('symbol', 'record_date', 'ex_date'))
    source, board, decision = (item[field]['file'] for field in ('implementation', 'proposal', 'decision'))
    implementation = PdfReader(ROOT / source).pages
    proposal = PdfReader(ROOT / board).pages
    vote = PdfReader(ROOT / decision).pages
    evidence = {}

    def capture(key, file, pages, pattern):
        match, evidence[key] = quote(file, pages, pattern)
        return match

    for role, file, pages in [('implementation', source, implementation), ('proposal', board, proposal),
                              ('vote', decision, vote)]:
        pattern = (rf'(?<!\d){symbol[2:]}(?!\d)' if role == 'proposal'
                   else rf'(?:证券代码|股票代码)[:：]?{symbol[2:]}')
        capture(role + '_identity', file, pages[:3], pattern)
    cash_pattern = r'每10股(?:拟|按|分配|派发|派|现金|红利|股利|人民币){1,16}([\d.]+)元'
    proposed = Decimal(capture('proposal_cash', board, proposal[:3], cash_pattern)[1]) / 10
    if symbol.startswith('sz') or symbol == 'sh600578':
        actual = Decimal(capture('implemented_cash', source, implementation[:2], cash_pattern)[1]) / 10
    else:
        actual = Decimal(capture('implemented_cash', source, implementation[:2], r'A股每股现金红利([\d.]+)元')[1])
    assert proposed == actual > 0, symbol
    capture('approval_attested', source, implementation[:2],
            rf'{fiscal}年(?:年度|度|第二次临时).{{0,39}}?股东(?:大会|会).{{0,19}}?审议通过')
    if symbol == 'sz002655':
        capture('voted_item', decision, vote, r'议案四《山东共达电声股份有限公司2016年度利润分配预案》')
        capture('passed', decision, vote[3:4], r'总表决情况:同意78,198,114股')
        evidence['passed']['page'] = 4
    elif symbol == 'sz000566':
        capture('passed', decision, vote, r'2017年度利润分配的预案》总表决情况:同意633,253,954股')
    else:
        capture('passed', decision, vote, r'利润分配(?:方案|预案)[^。]{0,28}?审议结果:通过')
    display_record, table_record = date_patterns(record)
    display_ex, table_ex = date_patterns(ex)
    if symbol.startswith('sh') and symbol != 'sh600578':
        capture('settlement_clock', source, implementation[:2],
                rf'股权登记日最后交易日除权\(息\)日现金红利发放日A股{table_record}-{table_ex}{table_ex}(?=\D|$)')
    else:
        capture('record_ex', source, implementation,
                rf'股权登记日(?:为)?[:：]?{display_record}.{{0,24}}?除(?:权除息|息)日(?:为)?[:：]?{display_ex}')
        capture('payment', source, implementation, rf'现金红利(?:发放日:|将于){display_ex}')
    if symbol == 'sz002655':
        capture('gross_paid_at_distribution', source, implementation,
                r'无限售流通股的个人.{0,20}?先按每10股派0\.110000元')
    else:
        capture('gross_paid_at_distribution', source, implementation, r'暂不扣缴(?:个人)?所得税')
    if symbol.startswith('sz'):
        short = capture('short_tax', source, implementation, r'每10股补缴税款([\d.]+)元')
        assert Decimal(short[1]) == actual * 2
    else:
        capture('short_tax', source, implementation, r'实际税负为(?:股息红利所得的)?20%')

    # A numerical share award or self-elected distribution makes the cash-only
    # adapter inapplicable. Stock-award boilerplate may appear in SSE templates.
    text = ''.join(unicodedata.normalize('NFKC', p.extract_text()) for p in implementation)
    compact = ''.join(text.split())
    assert not re.search(r'(?:送(?:红股)?|转增)(?:股份|股本|股票)?[1-9][\d.]*股|每10股转增|同时.{0,10}资本公积', compact)
    notice = item['implementation']['url'].split('/')[-2]
    assert date.fromisoformat(item['meeting']) < date.fromisoformat(notice) <= date.fromisoformat(record)
    return dict(event_id=f'v270_{symbol}_{ex}', symbol=symbol, announcement_date=notice, record_date=record,
                ex_date=ex, pay_date=ex, cash_per_share=str(actual), bonus_per_share='0', transfer_per_share='0',
                tax_regime='modern', tax_conflict=False, primary_verified=True, source_file=source,
                primary_sha256=sha(source), field_evidence=evidence)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for filename, digest in spec['frozen_sha256'].items():
        assert sha(filename) == digest, filename
    proved = [event(item, int(item['fiscal_year'])) for item in spec['sources']]
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, dict(status='PASS_IMPLEMENTED_AND_ADOPTED_MODERN_CASH', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=proved, qualified_win_rate=None))
    print(output, len(proved))


if __name__ == '__main__':
    run(sys.argv[1])
