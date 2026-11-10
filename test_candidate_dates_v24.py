"""Source parsing must expose conflicts and remain unreviewed."""
import unittest
from asr_candidate_dates_v24 import parse_document


class CandidateDates(unittest.TestCase):
    def parse(self,text):
        doc=dict(announcement_id='1',symbol='sh600004',file='source.pdf',sha256='frozen',title='实施公告',published_date='2021-08-07')
        return parse_document(doc,[text])

    def test_a_share_table_and_identity(self):
        d=self.parse('证券代码：600004\n股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日\nＡ股 2021/8/12 － 2021/8/13 2021/8/13')
        self.assertEqual(d['pair_candidate'],dict(record_date='2021-08-12',ex_date='2021-08-13'))
        self.assertEqual(d['candidate_status'],'PAIRED_UNREVIEWED');self.assertFalse(d['primary_reviewed'])

    def test_explicit_dates_can_span_pdf_whitespace(self):
        d=self.parse('证券代码:600004\n本次股权登记日为：2021 年 8 月 12 日，除权除息日为：2021 年 8 月 13 日。')
        self.assertEqual(d['pair_candidate']['ex_date'],'2021-08-13')
        self.assertIn('2021 年 8 月 12 日',d['quotes'][1]['quote'])

    def test_competing_date_pairs_never_pick_expected_date(self):
        d=self.parse('证券代码600004 股权登记日：2021/8/12 除息日：2021/8/13 原股权登记日：2021/8/10 原除息日：2021/8/11')
        self.assertIsNone(d['pair_candidate']);self.assertEqual(d['candidate_status'],'AMBIGUOUS_DATES')

    def test_unlabelled_dates_are_not_primary_candidates(self):
        d=self.parse('证券代码600004 2021/8/12 2021/8/13 2021/8/13')
        self.assertIsNone(d['pair_candidate'])

    def test_b_share_table_is_not_a_share_date(self):
        d=self.parse('证券代码600004 股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日 B股 2021/8/12 2021/8/13 2021/8/16')
        self.assertIsNone(d['pair_candidate'])

    def test_wrong_issuer_stays_unparsed(self):
        d=self.parse('证券代码600008 股权登记日2021/8/12 除息日2021/8/13')
        self.assertFalse(d['issuer_candidate_matches']);self.assertNotEqual(d['candidate_status'],'PAIRED_UNREVIEWED')

    def test_four_numeric_table_dates_are_ambiguous(self):
        d=self.parse('证券代码600004 股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日 A股 2021/8/12 2021/8/13 2021/8/16 2021/8/17')
        self.assertIsNone(d['pair_candidate'])

    def test_bonus_table_extra_date_cannot_shift_ex_date(self):
        d=self.parse('证券代码600004 股份类别 股权登记日 最后交易日 除权（息）日 新增无限售条件流通股份上市日 现金红利发放日 A股 2021/8/12 － 2021/8/13 2021/8/16 2021/8/13')
        self.assertEqual(d['pair_candidate'],dict(record_date='2021-08-12',ex_date='2021-08-13'))

    def test_b_share_explicit_date_is_kept_but_excluded(self):
        d=self.parse('证券代码600004 本次A股股权登记日2021/8/12 除权（除息）日2021/8/13。本次B股股权登记日2021/8/16 除息日2021/8/13。')
        self.assertEqual(d['pair_candidate'],dict(record_date='2021-08-12',ex_date='2021-08-13'))
        self.assertEqual(sum(q['kind'].startswith('excluded_') for q in d['quotes']),2)

    def test_two_codes_on_same_line_keep_first_code_boundary(self):
        d=self.parse('证券代码：600004 900004 股权登记日2021/8/12 除息日和现金红利发放日2021/8/13')
        self.assertTrue(d['issuer_candidate_matches']);self.assertEqual(d['pair_candidate']['ex_date'],'2021-08-13')

    def test_seven_digit_code_is_not_accepted(self):
        d=self.parse('证券代码：6000049 股权登记日2021/8/12 除息日2021/8/13')
        self.assertFalse(d['issuer_candidate_matches'])
