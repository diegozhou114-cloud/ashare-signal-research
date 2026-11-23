"""Synthetic ambiguity and reference-field checks; no market data reads."""
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from asr_archive_capability_v70 import load_table, numeric_observation, overlaps, probe


class ArchiveCapabilityTests(unittest.TestCase):
    def table(self, payload):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'raw.json.gz'
            path.write_bytes(gzip.compress(json.dumps(payload).encode()))
            return load_table(path, 'sh600001')

    def raw(self, rows, fields=None):
        return dict(symbol='sh600001', source='synthetic', error_code='0',
                    fields=fields or ['date', 'code', 'preclose'], rows=rows)

    def test_explicit_same_date_field_only(self):
        names, rows, state, _ = self.table(self.raw([['2020-01-02', 'sh.600001', '12.34']]))
        self.assertEqual(state, 'TABLE_AVAILABLE')
        self.assertEqual(probe(names, rows[0])['preclose']['preclose']['value'], '12.34')

    def test_empty_and_absent_are_distinct(self):
        self.assertEqual(probe(['preclose'], {'preclose':''})['preclose']['preclose']['state'], 'EMPTY')
        self.assertEqual(probe(['close'], {'close':'10'})['preclose'], {})

    def test_nonpositive_and_nonfinite_do_not_qualify(self):
        for value in ['0', '-1', 'NaN', 'Infinity', 'bad', True]:
            self.assertEqual(numeric_observation(value)['state'], 'INVALID')

    def test_duplicate_dates_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate archive date'):
            self.table(self.raw([['2020-01-02','sh.600001','1']] * 2))

    def test_wrong_security_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Wrong row security'):
            self.table(self.raw([['2020-01-02','sz.000001','1']]))

    def test_failed_response_not_observed(self):
        payload = self.raw([['2020-01-02','sh.600001','1']]); payload['error_code'] = '1'
        self.assertEqual(self.table(payload)[2], 'FAILED_PROVIDER_RESPONSE')

    def test_malformed_and_duplicate_fields_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Malformed raw row'):
            self.table(self.raw([['2020-01-02']]))
        with self.assertRaisesRegex(ValueError, 'duplicate archive fields'):
            self.table(self.raw([['2020-01-02','x','x']], ['date','code','code']))

    def test_unknown_container_preserved(self):
        self.assertEqual(self.table({'symbol':'sh600001', 'receipt':{}})[2], 'UNSUPPORTED_CONTAINER')

    def test_no_neighboring_close_or_adjusted_price_substitution(self):
        self.assertEqual(probe(['close','raw_close','open'], {'close':10,'raw_close':11,'open':12}),
                         {'preclose':{},'limit_up':{},'limit_down':{},'limit_reference':{}})

    def test_calendar_overlap_is_inclusive_and_not_entitlement(self):
        event = dict(record_date='2020-01-02', ex_date='2020-01-03')
        self.assertEqual(overlaps(event,'2020-01-02','2020-01-02'), ['record_date'])
        self.assertEqual(overlaps(event,'2020-01-04','2020-01-05'), [])


if __name__ == '__main__':
    unittest.main()
