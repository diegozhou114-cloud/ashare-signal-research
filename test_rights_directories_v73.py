"""Synthetic failure boundaries for cached directory coverage and source identity."""
import unittest

from research.inspect_rights_directories_v73 import (
    interval_coverage, matching_rows, source_identity_matches, source_records)


class DirectoryBoundaries(unittest.TestCase):
    def test_adjacent_and_overlapping_queries_do_not_double_count(self):
        covered, gaps, days = interval_coverage('2020-01-01','2020-01-10',
            [('2019-12-30','2020-01-03'),('2020-01-03','2020-01-05'),('2020-01-06','2020-01-08')])
        self.assertEqual((covered,gaps,days),([['2020-01-01','2020-01-08']],[['2020-01-09','2020-01-10']],8))

    def test_holes_and_empty_coverage_are_explicit(self):
        self.assertEqual(interval_coverage('2020-01-01','2020-01-05',
            [('2020-01-02','2020-01-02'),('2020-01-04','2020-01-04')]),
            ([['2020-01-02','2020-01-02'],['2020-01-04','2020-01-04']],
             [['2020-01-01','2020-01-01'],['2020-01-03','2020-01-03'],['2020-01-05','2020-01-05']],2))
        self.assertEqual(interval_coverage('2020-01-01','2020-01-05',[]),
                         ([],[['2020-01-01','2020-01-05']],0))

    def test_inverted_query_is_rejected(self):
        with self.assertRaises(ValueError):
            interval_coverage('2020-01-01','2020-01-05',[('2020-01-04','2020-01-02')])

    def test_publication_date_drives_leads_not_diagnostic_exact_date(self):
        m=dict(index=1,symbol='sh600000',file='synthetic')
        rows=[dict(symbol='sh600000',published_date='2020-01-02',exact_date='2099-01-01',title='权益分派实施公告'),
              dict(symbol='sh600000',published_date='2010-01-01',exact_date='2020-01-03',title='权益分派实施公告'),
              dict(symbol='sz000001',published_date='2020-01-02',exact_date='2020-01-03',title='权益分派实施公告')]
        actual=matching_rows(dict(symbol='sh600000',ex_date='2020-01-03'),[(m,dict(rows=rows))],
                             1,1,'权益分派.*实施','除权')
        self.assertEqual([r['directory_row_index'] for r in actual],[0])

    def test_wrong_issuer_or_wrong_identifier_never_matches(self):
        lead=dict(symbol='sh600000',announcement_id='123',url='https://example/123.PDF')
        self.assertFalse(source_identity_matches(lead,dict(symbol='sz000001',announcement_id='123')))
        self.assertFalse(source_identity_matches(lead,dict(symbol='sh600000',announcement_id='456',url=lead['url'])))
        self.assertFalse(source_identity_matches(lead,dict(symbol='sh600000')))
        self.assertTrue(source_identity_matches(lead,dict(symbol='sh600000',announcement_id='123')))
        self.assertTrue(source_identity_matches(lead,dict(url=lead['url'])))

    def test_nested_provenance_does_not_leak_to_sibling(self):
        rows=list(source_records([dict(symbol='sh600000',announcement_id='123',
            receipt=dict(file='one.pdf',sha256='a')),dict(file='two.pdf',sha256='b')]))
        self.assertEqual(rows[0]['announcement_id'],'123')
        self.assertEqual(rows[0]['pointer'],'/0/receipt')
        self.assertNotIn('announcement_id',rows[1])


if __name__ == '__main__':
    unittest.main()
