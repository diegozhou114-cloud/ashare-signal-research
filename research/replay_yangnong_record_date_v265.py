"""Adopt Yangnong's record date while keeping its share settlement unresolved."""
from decimal import Decimal
import gzip
import json
import re
import sys
from unittest.mock import patch

from pypdf import PdfReader

import replay_yonyou_transfer_registered_v264 as previous
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, key, read, sha, write
import run_shanghai_cash_batch_v183 as engine


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, fingerprint in spec['frozen_sha256'].items():
        assert sha(file) == fingerprint, file
    document = spec['yangnong_implementation']
    cover = PdfReader(ROOT / document).pages[0].extract_text()
    assert re.search(r'证券代码：600486\s+证券简称：\s*扬农化工', cover)
    clocks = re.search(r'股权登记日：(2014年4月23日)\s*●\s*除权日及除息日：(2014年4月24日)', cover)
    assert clocks, 'The implementation announcement must bind both dates'
    symbol, record, ex_date = 'sh600486', '2014-04-23', '2014-04-24'
    old_execute = engine.execute

    def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
        target = catalog.symbol.eq(symbol) & catalog.ex_date.eq(ex_date)
        if target.any():
            assert target.sum() == 1
            assert not any(event['symbol'] == symbol and event['ex_date'] == ex_date for event in cash + mixed)
            catalog = catalog.copy()
            catalog.loc[target, 'record_date'] = record
            catalog.loc[target, 'record_date_primary_verified'] = True
        return old_execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

    with patch.object(engine, 'execute', execute):
        previous.run(action, protocol)
    if action != 'audit':
        return

    def cases(directory):
        with gzip.open(ROOT / directory / 'cases.jsonl.gz', 'rt') as stream:
            return {key(row['result']): row for row in map(json.loads, stream)}

    archived = cases(spec['yangnong_old_replay'])
    updated = cases(spec['data_directory'])
    assert set(archived) == set(updated)
    checks = []
    for identity, row in updated.items():
        prior = archived[identity]
        if prior['result'] == row['result'] and prior['replay_detail'] == row['replay_detail']:
            continue
        before, after = prior['replay_detail'], row['replay_detail']
        interruption = prior['result']['first_interruption']
        assert interruption and (interruption['symbol'], interruption['record_date'],
                                 interruption['ex_date']) == (symbol, record, ex_date)
        for col in ('orders', 'equity', 'simulated_journal'):
            assert [r for r in before[col] if r['date'] <= record] == [r for r in after[col] if r['date'] <= record]
        close, = [r for r in before['equity'] if r['state'] == 'KNOWN_DIAGNOSTIC' and r['date'] == record]
        assert close['physical_shares'].get(symbol, 0) == close['tax_shares'].get(symbol, 0) == 0
        sale, = [r for r in before['orders'] if r['date'] == record and r['symbol'] == symbol and r['side'] == 'sell']
        assert sale['filled_qty'] > 0 and all(c['event']['symbol'] != symbol for c in after['claims'])
        pnl = row['result']['net_pnl_cny']
        if pnl is not None:
            assert Decimal(pnl) == Decimal(row['result']['end_cash_cny']) - Decimal(200000)
        checks.append(dict(signal=identity[0], model=identity[1], slippage_bps=identity[2],
                           sold_on_record_date=sale['filled_qty'], record_close_shares=0,
                           net_pnl_cny=pnl, remaining_interruption=row['result']['first_interruption']))
    assert len(checks) == 6
    folder = ROOT / spec['audit_report_directory']
    write(folder / 'yangnong_record_date.json', dict(checked_at=utcnow(), record_date=record, ex_date=ex_date,
          source_file=document, source_sha256=sha(document), page=1, record_date_clause=clocks[0],
          audit_sha256=sha(folder / 'verification.json'), cases=checks,
          qualified_share_settlement=False, qualified_win_rate=None))


if __name__ == '__main__':
    run(*sys.argv[1:])
