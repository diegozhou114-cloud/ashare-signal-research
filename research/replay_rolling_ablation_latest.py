"""Recompute the same four historical models on the enriched execution evidence."""
import socket
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_bulk_entry_v104a import batch_classify
from asr_inherited_pauses_v96 import classify as classify_sells, pause_on
from asr_signal_audit_v87 import committed
from classify_bangjie_opening_v252 import source as bangjie
from classify_zunyou_opening_v251 import source as zunyou
import replay_modern_stock_and_cash as event_ledger
import replay_rolling_ablation as rolling
from replay_stock_dividend_exit_v247 import StockDividendExitReplay, huatai
from replay_verified_modern_cash import offline, verified_events
from run_cash_conservation_v139 import ROOT, read, sha


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    facts = []
    for reader, contract in zip((zunyou, bangjie), spec['single_halt_protocols'], strict=True):
        fact, _, _ = reader(read(contract))
        facts.append(fact)
    for report in spec['additional_opening_audits']:
        proof = read(report)
        assert proof['status'] == 'PASS_ISSUER_HALT_WINDOWS_AND_ORIGINAL_ORDERS'
        assert proof['new_fills'] == 0
        facts.extend(proof['facts'])
    assert len({fact['fact_id'] for fact in facts}) == len(facts)

    def verified_cash(path):
        if path != spec['legacy_cash_source']:
            return verified_events(path)
        proof = read(path)
        assert proof['status'] == 'PASS_SHUNXIN_ADOPTED_LEGACY_CASH'
        for event in proof['accepted_events']:
            assert sha(event['source_file']) == event['primary_sha256']
            for ref in event['field_evidence'].values():
                assert sha(ref['source_file']) == ref['source_sha256']
                page = PdfReader(ROOT / ref['source_file']).pages[ref['page'] - 1].extract_text()
                assert page[ref['start']:ref['end']] == ref['quote']
        return proof['accepted_events']

    def run_replay(contract):
        inherited = rolling.engine.classify

        def classify(detail, buy, sell, interval, old_pauses, calendar):
            result, evidence = inherited(detail, buy, sell, interval, old_pauses, calendar)
            expected = {}
            for gap in result['unknown_execution_inputs']:
                fact = pause_on(facts, gap['symbol'], gap['date'])
                if fact:
                    expected[gap['symbol'], gap['date']] = dict(symbol=gap['symbol'], exact_opening_date=gap['date'],
                                                                fact_id=fact['fact_id'])
            result, new_buy = batch_classify(dict(detail, result=result), list(expected.values()))
            result, new_sell = classify_sells(dict(detail, result=result), facts, calendar)
            evidence['added_buy_proofs'] = new_buy
            evidence['added_sell_proofs'] = new_sell
            return result, evidence

        with patch.object(rolling.engine, 'classify', classify):
            rolling.run_all(contract)

    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(huatai, 'HuataiReplay', StockDividendExitReplay),
          patch.object(event_ledger, 'verified_events', verified_cash), patch.object(rolling.engine, 'run', run_replay)):
        rolling.stock.replay(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
