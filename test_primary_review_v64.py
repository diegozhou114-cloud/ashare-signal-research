import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import asr_primary_review_v64 as r


class BoundTests(unittest.TestCase):
    def test_resumption_session_excluded(self):
        c = dict(start_date='2013-05-20', end_date='2013-05-23', end_kind='RESUMPTION_EXCLUSIVE')
        self.assertTrue(r.contains('2013-05-20', c)); self.assertTrue(r.contains('2013-05-22', c))
        self.assertFalse(r.contains('2013-05-23', c)); self.assertFalse(r.contains('2013-05-19', c))

    def test_inclusive_confirmation_does_not_extend(self):
        c = dict(start_date='2013-05-20', end_date='2013-05-23', end_kind='CONFIRMED_THROUGH_INCLUSIVE')
        self.assertTrue(r.contains('2013-05-23', c)); self.assertFalse(r.contains('2013-05-24', c))

    def test_open_end_does_not_cover_any_date(self):
        self.assertFalse(r.contains('2013-05-20', dict(start_date='2013-05-20', end_date=None)))

    def test_reversed_or_unknown_bounds_rejected(self):
        for c in [dict(start_date='2013-05-23', end_date='2013-05-20', end_kind='RESUMPTION_EXCLUSIVE'),
                  dict(start_date='2013-05-20', end_date='2013-05-23', end_kind='EXPECTED')]:
            with self.assertRaises(ValueError): r.contains('2013-05-20', c)

    def test_dated_quote_supports_spaces_and_leading_zeroes(self):
        self.assertTrue(r.dated('2013 年 05 月 20 日', '2013-05-20'))
        self.assertFalse(r.dated('2013年5月21日', '2013-05-20'))

    def test_forecast_cannot_close_evidence_interval(self):
        claim = dict(start_date='2013-05-20', end_date='2013-05-23', end_kind='RESUMPTION_EXCLUSIVE',
                     reviewed_as_affirmative_issuer_state=True,
                     issuer_evidence=dict(quote='证券代码000661'), start_evidence=dict(quote='自2013年5月20日停牌'),
                     end_evidence=dict(quote='预计2013年5月23日复牌'))
        with patch.object(r, 'checked_quote', side_effect=lambda p, *args: p['quote']):
            with self.assertRaisesRegex(ValueError, 'Forecast'):
                r.checked_claim(claim, 'sz000661', '2013-05-20', {})

    def test_other_issuer_header_rejected(self):
        claim = dict(start_date='2013-05-20', end_date='2013-05-23', end_kind='RESUMPTION_EXCLUSIVE',
                     reviewed_as_affirmative_issuer_state=True, issuer_evidence=dict(quote='证券代码000662'))
        with patch.object(r, 'checked_quote', side_effect=lambda p, *args: p['quote']):
            with self.assertRaisesRegex(ValueError, 'Issuer code'):
                r.checked_claim(claim, 'sz000661', '2013-05-20', {})


class SourceProofTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'source.bin').write_bytes(b'%PDF-test-source')
        (self.root/'pages.json').write_text(json.dumps([dict(page=1, text='000661 2013年5月20日停牌')]))
        (self.root/'page.png').write_bytes(b'reviewed-render')
        self.document = dict(symbol='sz000661', source_status='PDF_TEXT_EXTRACTED_NOT_REVIEWED',
                             source_file='source.bin', source_sha256=r.sha(self.root/'source.bin'),
                             pages_file='pages.json', pages_sha256=r.sha(self.root/'pages.json'))
        self.proof = dict(announcement_id='100001', page=1, start=0, end=6, quote='000661',
                          visually_reviewed=True, visual_file='page.png', visual_sha256=r.sha(self.root/'page.png'))

    def verify(self, symbol='sz000661'):
        with patch.object(r, 'ROOT', self.root):
            return r.checked_quote(self.proof, symbol, {'100001': self.document})

    def test_wrong_document_issuer_rejected(self):
        with self.assertRaisesRegex(ValueError, 'issuer'): self.verify('sz000662')

    def test_changed_raw_document_rejected(self):
        (self.root/'source.bin').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'source changed'): self.verify()

    def test_changed_quote_or_page_rejected(self):
        self.proof['quote'] = '000662'
        with self.assertRaisesRegex(ValueError, 'quote'): self.verify()
        self.proof['page'] = 2
        with self.assertRaisesRegex(ValueError, 'source page'): self.verify()

    def test_missing_visual_review_or_changed_render_rejected(self):
        self.proof['visually_reviewed'] = False
        with self.assertRaisesRegex(ValueError, 'visual review'): self.verify()
        self.proof['visually_reviewed'] = True
        (self.root/'page.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'image changed'): self.verify()


if __name__ == '__main__':
    unittest.main()
