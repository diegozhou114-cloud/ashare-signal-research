"""Verify and replay Tiandiyuan's adopted cash-only distribution."""
from decimal import Decimal, ROUND_HALF_UP
import re
import socket
import sys
from unittest.mock import patch

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from audit_verified_modern_cash_rounding import verify_claim
from replay_verified_modern_cash import offline, verified_events
import replay_stock_dividend_exit_v247 as stock_exit
from run_cash_conservation_v139 import ROOT, read, sha, write


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    receipts = [row for collection in spec['collections'] for row in read(collection)['results']]
    assert {r['announcement_id'] for r in receipts} == {'1213760454', '1212917192', '1213270024'}
    originals = {r['announcement_id']: r['response'] for r in receipts if r['ok']}
    for source in originals.values():
        assert source['http_status'] == 200 and sha(source['file']) == source['sha256']
    implementation = '1213760454'
    evidence = {}

    def clause(key, document, page, pattern):
        src = originals[document]
        body = PdfReader(ROOT / src['file']).pages[page - 1].extract_text()
        found = re.search(pattern, body)
        assert found is not None, key
        evidence[key] = dict(source_file=src['file'], source_sha256=src['sha256'], page=page,
                             start=found.start(), end=found.end(), quote=found[0])
        return found.groups()

    clause('identity', implementation, 1, r'证券代码：600665\s+证券简称：天地源')
    clause('cash_calendar', implementation, 1, r'Ａ股\s+2022/6/27\s+－\s+2022/6/28\s+2022/6/28')
    clause('approval_date', implementation, 1, r'2022\s*年\s*4\s*月\s*29\s*日\s*的\s*2021\s*年年度股东大会审议通过')
    base, rate, amount = clause('implementation_totals', implementation, 1,
        r'公司总股本\s*([\d,]+)\s*股为基数，\s*每股派发\s*现金红利\s*([\d.]+)\s*元（含税）\s*，共计派发现金红利\s*([\d,.]+)\s*元')
    clause('investor_tax', implementation, 2,
        r'公司暂不扣缴个人所得税，\s*每股实际派发现金红利为\s*0\.131\s*元')
    clause('tax_tiers', implementation, 2,
        r'实际税负为\s*20%；[^；]+实际税负为\s*10%；持股期限超过\s*1\s*年的，\s*股息红利所得暂免征收个人所得税')
    per_ten, = clause('adopted_amount', '1212917192', 27, r'金红利每\s*10\s*股\s*([\d.]+)\s*元')
    clause('adopted_no_shares', '1212917192', 27, r'2021\s*年不送红股、不进行资本公积转增股本')
    clause('approval_item', '1213270024', 2, r'5、\s*议案名称：关于公司\s*2021\s*年度利润分配预案的议案\s*$')
    clause('approval_result', '1213270024', 3,
           r'天\s*地\s*源\s*股\s*份\s*有\s*限\s*公\s*司\s*审议结果：通过')
    assert rate == '0.131' and Decimal(rate) * 10 == Decimal(per_ten)
    assert (Decimal(base.replace(',', '')) * Decimal(rate)).quantize(Decimal('.01'), ROUND_HALF_UP) == Decimal(amount.replace(',', ''))
    event = dict(event_id='v248_sh600665_2022-06-28', symbol='sh600665', announcement_date='2022-06-21',
                 record_date='2022-06-27', ex_date='2022-06-28', pay_date='2022-06-28',
                 cash_per_share=rate, bonus_per_share='0', transfer_per_share='0', tax_regime='modern',
                 tax_conflict=False, primary_verified=True, primary_sha256=originals[implementation]['sha256'],
                 source_file=originals[implementation]['file'], field_evidence=evidence)
    path = ROOT / spec['report']
    path.parent.mkdir(parents=True, exist_ok=True)
    write(path, dict(status='PASS_TIANDIYUAN_ADOPTED_PURE_CASH', checked_at=utcnow(), protocol_sha256=sha(protocol),
                     accepted_events=[event], actual_broker_reconciled=False, qualified_win_rate=None))
    print(path)


def replay(protocol):
    spec = read(protocol)
    cash = verified_events(spec['tiandiyuan_cash_terms'])
    engine, original = stock_exit.prior.prior.replay, stock_exit.prior.prior.replay.run

    def new_only(contract):
        with patch.object(engine, 'new_events', return_value=cash):
            original(contract)

    with patch.object(engine, 'run', new_only):
        stock_exit.prior.replay(protocol)


if __name__ == '__main__':
    action, protocol = sys.argv[1:]
    committed(protocol)
    for source, digest in read(protocol)['frozen_sha256'].items():
        assert sha(source) == digest, source
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline),
          patch.object(stock_exit.huatai, 'HuataiReplay', stock_exit.StockDividendExitReplay),
          patch.object(stock_exit.prior.audit, 'verify_claim', verify_claim)):
        {'verify': verify, 'replay': replay, 'audit': stock_exit.prior.audit.run}[action](protocol)
