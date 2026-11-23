from pathlib import Path
import tempfile
import unittest

import pymupdf

import asr_gap_documents_v62 as d


class SourceQueueTests(unittest.TestCase):
    def row(self, symbol='sh600000', ident='100001', day='2013-01-01'):
        return dict(symbol=symbol, announcement_id=ident, published_date=day,
                    url=f'https://static.cninfo.com.cn/finalpage/{day}/{ident}.PDF', full_directory='True')

    def test_document_order_uses_publication_and_identity(self):
        rows = [self.row('sz000001','100002'), self.row(), self.row('sh600003','100003','2013-01-02')]
        self.assertEqual([r['announcement_id'] for r in d.ordered_documents(rows[::-1])], ['100001','100002','100003'])

    def test_duplicate_or_incomplete_source_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            d.ordered_documents([self.row()]*2)
        row=self.row();row['full_directory']='False'
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            d.ordered_documents([row])

    def test_unapproved_document_url_not_accepted(self):
        row=self.row();row['url']='https://other.example/file.pdf'
        with self.assertRaisesRegex(ValueError, 'Unapproved'):
            d.ordered_documents([row])


class ExtractionTests(unittest.TestCase):
    def test_html_with_pdf_extension_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'fake.PDF';path.write_bytes(b'<html>not a document</html>')
            with self.assertRaisesRegex(ValueError, 'Not a PDF'):
                d.source_pages(path)

    def test_every_page_extracted_and_page_order_preserved(self):
        with tempfile.TemporaryDirectory() as name:
            path=Path(name)/'two.pdf'
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72,72),'PAGE ONE 2013-01-21')
                pdf.new_page().insert_text((72,72),'PAGE TWO 2013-01-23')
                pdf.save(path)
            pages=d.source_pages(path)
            self.assertEqual([p['page'] for p in pages],[1,2])
            self.assertIn('PAGE ONE',pages[0]['text']);self.assertIn('PAGE TWO',pages[1]['text'])

    def test_state_terms_keep_offsets_and_do_not_infer_effective_dates(self):
        text='预计复牌时间未定。股票停牌。'
        rows=d.passage_candidates([dict(page=3,text=text)])
        self.assertEqual(rows[0]['page'],3)
        self.assertEqual([text[s['start']:s['end']] for s in rows[0]['spans']],['复牌','停牌'])
        self.assertNotIn('effective_date',rows[0])


if __name__ == '__main__':
    unittest.main()
