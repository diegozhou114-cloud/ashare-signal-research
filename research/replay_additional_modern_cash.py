"""Replay new cash evidence while retaining the audited historical ledger."""
import sys
from unittest.mock import patch

from pypdf import PdfReader

from replay_adopted_cash_after_v248 import run
import replay_modern_stock_and_cash as ledger
from replay_verified_modern_cash import verified_events
from run_cash_conservation_v139 import ROOT, read, sha


def process(action, protocol):
    spec = read(protocol)

    def load_event(file):
        if file != spec['legacy_cash_source']:
            return verified_events(file)
        proof = read(file)
        assert proof['status'] == 'PASS_SHUNXIN_ADOPTED_LEGACY_CASH'
        for event in proof['accepted_events']:
            assert event['tax_regime'] == 'legacy' and event['primary_verified']
            assert sha(event['source_file']) == event['primary_sha256']
            for reference in event['field_evidence'].values():
                assert sha(reference['source_file']) == reference['source_sha256']
                page = PdfReader(ROOT / reference['source_file']).pages[reference['page'] - 1].extract_text()
                assert page[reference['start']:reference['end']] == reference['quote']
        return proof['accepted_events']

    with patch.object(ledger, 'verified_events', load_event):
        run(action, protocol)


if __name__ == '__main__':
    process(*sys.argv[1:])
