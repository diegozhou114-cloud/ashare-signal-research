"""Adversarial checks for new multi-page citations and historical boundaries."""
import unittest

from research.verify_supplement_review_v66 import boundary, interval, joined_proof


class SupplementalEvidenceTests(unittest.TestCase):
    def test_actual_cross_page_resumption_sentence(self):
        pages = {('a', 1): '公司股票将于2019年4月9日开\n', ('a', 2): '市起复牌。随后公告'}
        parts = [dict(announcement_id='a', page=1, start=0, end=18, quote='公司股票将于2019年4月9日开\n'),
                 dict(announcement_id='a', page=2, start=0, end=5, quote='市起复牌。')]
        parts[0]['end'] = len(pages['a', 1])
        boundary(joined_proof(parts, pages), '2019-04-09', '复牌')

    def test_nonadjacent_and_different_pdf_cannot_be_joined(self):
        for ident, page in [('b', 2), ('a', 3), ('a', 1)]:
            parts = [dict(announcement_id='a', page=1, start=0, end=1, quote='甲'),
                     dict(announcement_id=ident, page=page, start=0, end=1, quote='乙')]
            with self.subTest(ident=ident, page=page), self.assertRaises(ValueError):
                joined_proof(parts, {('a', 1): '甲', (ident, page): '乙'})

    def test_cannot_omit_intervening_condition_at_page_tail(self):
        parts = [dict(announcement_id='a', page=1, start=0, end=1, quote='甲'),
                 dict(announcement_id='a', page=2, start=0, end=1, quote='乙')]
        with self.assertRaises(ValueError):
            joined_proof(parts, {('a', 1): '甲如果获批', ('a', 2): '乙'})

    def test_cannot_omit_intervening_condition_at_next_page_head(self):
        parts = [dict(announcement_id='a', page=1, start=0, end=1, quote='甲'),
                 dict(announcement_id='a', page=2, start=4, end=5, quote='乙')]
        with self.assertRaises(ValueError):
            joined_proof(parts, {('a', 1): '甲', ('a', 2): '如果获批乙'})

    def test_changed_or_out_of_range_span_rejected(self):
        for start, end, quote in [(0, 2, '甲'), (-1, 1, '甲'), (0, 1, '乙'), (False, 1, '甲')]:
            with self.subTest(start=start, end=end, quote=quote), self.assertRaises(ValueError):
                joined_proof([dict(announcement_id='a', page=1, start=start, end=end, quote=quote)], {('a', 1): '甲'})

    def test_forecast_and_conditional_resumptions_rejected(self):
        for word in ['预计', '拟于', '若获批', '如果获批', '不晚于']:
            with self.subTest(word=word), self.assertRaises(ValueError):
                boundary(word+'2019年4月9日复牌', '2019-04-09', '复牌')

    def test_signature_date_does_not_establish_stock_state(self):
        with self.assertRaises(ValueError):
            boundary('董事会2019年4月9日', '2019-04-09', '复牌')

    def test_exclusive_resumption_is_not_a_suspension_day(self):
        c = dict(start_date='2019-04-01', end_date='2019-04-09', end_kind='RESUMPTION_EXCLUSIVE')
        with self.assertRaises(ValueError):
            interval(c, '2019-04-09')

    def test_continuation_confirmation_is_inclusive(self):
        c = dict(start_date='2018-08-23', end_date='2018-09-04', end_kind='CONFIRMED_THROUGH_INCLUSIVE')
        interval(c, '2018-09-04')
        with self.assertRaises(ValueError):
            interval(c, '2018-09-05')


if __name__ == '__main__':
    unittest.main()
