from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_recover_market_history import inventory, verify_bar


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT / 'data_research')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.spec = dict(history_start='2025-01-01', day='2026-11-20', required_sessions_by_symbol={})

    def bars(self, directory, symbol, dates):
        canonical = directory / 'live' / 'canonical' / symbol
        canonical.mkdir(parents=True)
        table = canonical / 'bars.parquet'
        pd.DataFrame({'date': dates}).to_parquet(table)
        row = dict(symbol=symbol, ok=True, bars=str(table), bars_sha256=sha(table),
                   rows=len(dates), start=self.spec['history_start'], end=self.spec['day'])
        write_json(canonical / 'result.json', row)
        return row

    def test_resume_after_process_ends_before_writing_batch_receipt(self):
        original = self.root / 'original'
        saved = self.bars(original, 'sh600000', ['2026-11-20'])
        batch = self.root / 'batch-01'
        batch.mkdir()
        symbols = ['sh600000', 'sz000001', 'sh600004', 'sz000002']
        write_json(batch / 'start.json', {'symbols': symbols[1:]})
        self.bars(batch, 'sz000001', ['2026-11-20'])
        request = batch / 'live/vendor/sh600004/eastmoney/http/01'
        request.mkdir(parents=True)
        write_json(request / 'request.json', {})
        partial = batch / 'live/canonical/sh600004/result.json'
        partial.parent.mkdir()
        partial.write_text('{"symbol":')

        known, pending, initial, requests = inventory(
            self.root, self.spec, original, [dict(saved, source_mode='ASRDataClient')], symbols)
        self.assertEqual(set(known), {'sh600000', 'sz000001'})
        self.assertEqual(pending, ['sz000002', 'sh600004'])
        self.assertEqual((initial, requests), (1, 1))

    def test_suspension_conflict_and_modified_table_are_rejected(self):
        symbol = 'sz000001'
        self.spec['required_sessions_by_symbol'][symbol] = ['2026-11-19']
        row = self.bars(self.root, symbol, ['2026-11-19', '2026-11-20'])
        self.assertFalse(verify_bar(self.root, symbol, row, self.spec))
        Path(row['bars']).write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Invalid canonical receipt'):
            verify_bar(self.root, symbol, row, self.spec)
