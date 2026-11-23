"""Verify and replay Shunxin's legacy cash dividend with explicit withholding."""
from decimal import Decimal as D
import re
import sys
from unittest.mock import patch

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from check_cash_economics_v139 import money, rate
import replay_adopted_cash_after_v248 as batch
import replay_modern_stock_and_cash as inherited
from replay_verified_modern_cash import verified_events
from run_cash_conservation_v139 import ROOT, read, sha, write


def review(protocol):
    spec = read(protocol)
    sources = {'implementation': spec['implementation']}
    for label, item in spec['receipts'].items():
        receipt = next(r['response'] for r in read(item['collection'])['results']
                       if r['announcement_id'] == item['announcement_id'] and r['ok'])
        assert sha(receipt['file']) == receipt['sha256'] and receipt['http_status'] == 200
        sources[label] = receipt['file']
    evidence = {}

    def quote(name, document, page, pattern):
        source = sources[document]
        body = PdfReader(ROOT / source).pages[page - 1].extract_text()
        match = re.search(pattern, body)
        assert match is not None, name
        evidence[name] = dict(source_file=source, source_sha256=sha(source), page=page, start=match.start(),
                             end=match.end(), quote=match[0])
        return match.groups()

    quote('zero_shares', 'proposal', 2,
          r'570,589,992\s*股为基数，向全体股东每\s*10\s*股派发现金红利\s*1\.00\s*元（含\s*税）\s*，送红股\s*0\s*股（含税）\s*，不以公积金转增股本')
    quote('approval', 'decision', 3, r'（五）审议通过了《公司\s*2014\s*年度利润分配预案》')
    quote('identity', 'implementation', 1, r'股票简称：顺鑫农业\s+股票代码：\s*000860')
    gross, = quote('cash', 'implementation', 1,
                   r'总股本\s*570,589,992\s*股为基\s*数，向全体股东每\s*10\s*股派\s*([\d.]+)\s*元人民币现金')
    initial, = quote('initial_withholding', 'implementation', 1, r'先按每\s*10\s*股派\s*([\d.]+)\s*元')
    short, medium = quote('supplements', 'implementation', 1,
        r'每\s*10\s*股补缴税款\s*([\d.]+)\s*元；[^；]+每\s*10\s*股补缴税款\s*([\d.]+)\s*元；持股超过\s*1\s*年的，不需补缴税款')
    quote('record_and_ex', 'implementation', 2,
          r'股权登记日为：\s*2015\s*年\s*4\s*月\s*28\s*日，除权除息日为：\s*2015\s*年\s*4\s*月\s*29\s*日')
    quote('payment', 'implementation', 2, r'现金红利将于\s*2015\s*年\s*4\s*月\s*29\s*日')
    cash, net, t1, t2 = (D(value) / 10 for value in (gross, initial, short, medium))
    assert (cash, net, t1, t2) == (D('.1'), D('.095'), D('.015'), D('.005'))
    event = dict(event_id='v250_sz000860_2015-04-29', symbol='sz000860',
                 announcement_date='2015-04-22', record_date='2015-04-28', ex_date='2015-04-29',
                 pay_date='2015-04-29', cash_per_share=str(cash), bonus_per_share='0', transfer_per_share='0',
                 announced_net_cash_per_share=str(net), announced_short_supplement_per_old_share=str(t1),
                 announced_medium_supplement_per_old_share=str(t2), tax_regime='legacy', tax_conflict=False,
                 primary_verified=True, source_file=sources['implementation'],
                 primary_sha256=sha(sources['implementation']), field_evidence=evidence)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_SHUNXIN_ADOPTED_LEGACY_CASH', checked_at=utcnow(),
                       accepted_events=[event], protocol_sha256=sha(protocol), qualified_win_rate=None))
    print(output)


def check_claim(event, detail, claim):
    rows = detail['simulated_journal']
    symbol = event['symbol']
    buy, = [r for r in rows if r.get('symbol') == symbol and r['kind'] == 'buy']
    quantity = claim['original_qty']
    assert claim['event'] == event and buy['quantity'] == quantity > 0 and buy['date'] <= event['record_date']
    gross, net = money(D('.1') * quantity), money(D('.095') * quantity)
    assert D(claim['gross']) == gross and D(claim['net_cash']) == net
    assert D(claim['upfront_tax']) == gross - net
    known = {row['date'] for row in detail['equity'] if row['state'] == 'KNOWN_DIAGNOSTIC'}
    sales = [r for r in rows if r.get('symbol') == symbol and r['kind'] == 'sell' and r['date'] in known]
    remain, locked = quantity, D(0)
    for sell in sales:
        assert event['record_date'] < sell['date'] and sell['quantity'] <= remain
        remain -= sell['quantity']
        locked += money(D('.1') * sell['quantity'] * rate(event, buy['date'], sell['date']))
    assert claim['remaining_qty'] == remain and D(claim['locked_tax']) == locked
    released = [r for r in rows if r.get('event_id') == event['event_id']]
    paid = -sum((D(r['cash_delta']) for r in released if r['kind'] == 'SIMULATED_TAX_DEBIT'), D(0))
    assert D(claim['tax_paid']) == paid and 0 <= paid <= locked
    credits = [(r['date'], D(r['cash_delta'])) for r in released if r['kind'] == 'cash_dividend']
    assert claim['paid'] == (event['pay_date'] in known)
    assert credits == ([(event['pay_date'], net)] if claim['paid'] else [])
    return dict(event_id=event['event_id'], qty=quantity, initial_cash_cny=str(net), withheld_cny=str(gross - net),
                supplement_paid_cny=str(paid), remaining_qty=remain)


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    if action == 'review':
        return review(protocol)

    def source_loader(filename):
        if filename != spec['new_cash_source']:
            return verified_events(filename)
        proof = read(filename)
        assert proof['status'] == 'PASS_SHUNXIN_ADOPTED_LEGACY_CASH'
        for event in proof['accepted_events']:
            assert sha(event['source_file']) == event['primary_sha256']
            for ref in event['field_evidence'].values():
                assert sha(ref['source_file']) == ref['source_sha256']
                text = PdfReader(ROOT / ref['source_file']).pages[ref['page'] - 1].extract_text()
                assert text[ref['start']:ref['end']] == ref['quote']
        return proof['accepted_events']

    with (patch.object(batch.prior, 'verified_events', source_loader),
          patch.object(inherited, 'verified_events', source_loader),
          patch.object(batch, 'verify_claim', check_claim)):
        batch.run(action, protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
