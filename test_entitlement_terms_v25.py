"""Semantic boundary checks: uncertainty must not become executable terms."""
import unittest
from asr_entitlement_terms_v25 import parse_terms


class TermsTests(unittest.TestCase):
    def parse(self,*pages):
        document=dict(announcement_id='1',symbol='sz000001',title='权益分派实施公告',file='source.pdf',
            sha256='sourcehash',text_file='text.json',text_sha256='texthash')
        return parse_terms(document,list(pages))

    def test_per10_cash_and_exact_precision(self):
        d=self.parse('向全体股东每10股派1.250000元人民币现金（含税；扣税后，QFII每10股派1.125元）。')
        self.assertEqual(d['fields']['gross_cash_per_share']['value'],'0.125')
        c=d['candidates']['gross_cash_per_share'][0]
        self.assertEqual((c['unit_shares'],c['literal_amount']),(10,'1.250000'))

    def test_rmb_placement_variants(self):
        for sentence in ['每股派发现金红利人民币0.12元（含税）','每10股派发现金人民币1.2元（含税）',
            '每10股派人民币1.2元现金（含税）','每股现金红利0.12元人民币（含税）']:
            with self.subTest(sentence=sentence):self.assertEqual(self.parse(sentence)['fields']['gross_cash_per_share']['value'],'0.12')

    def test_equal_decimal_literals_not_conflicts(self):
        d=self.parse('每10股转增7股。每10股转增7.00股。')
        self.assertEqual(d['fields']['transfer_per_share']['status'],'UNIQUE_UNREVIEWED')

    def test_different_plan_ratios_stay_conflicting(self):
        d=self.parse('原方案每10股派6元（含税）。实施每10股派5.971178元（含税）。')
        self.assertEqual(d['fields']['gross_cash_per_share']['status'],'CONFLICT_UNREVIEWED')
        self.assertIsNone(d['fields']['gross_cash_per_share']['value'])

    def test_net_cash_not_gross(self):
        d=self.parse('扣税后，QFII每10股派0.9元；自然人先按每10股派0.95元。')
        self.assertEqual(d['fields']['gross_cash_per_share']['status'],'UNKNOWN')

    def test_foreign_currency_not_cny(self):
        d=self.parse('B股每股现金红利0.02美元（含税）。H股每股派2.49港元（含税）。')
        self.assertEqual(d['fields']['gross_cash_per_share']['status'],'UNKNOWN')

    def test_b_share_rmb_clause_is_excluded(self):
        d=self.parse('A股每股现金红利0.1元（含税）；B股每股现金红利0.2元（含税）。')
        self.assertEqual(d['fields']['gross_cash_per_share']['value'],'0.1')
        self.assertTrue(any(c['exclusion_reason']=='OTHER_SHARE_CLASS_CONTEXT' for c in d['candidates']['gross_cash_per_share']))

    def test_unknown_not_implicit_zero(self):
        d=self.parse('本次每股现金红利0.1元（含税）。')
        for field in ['bonus_per_share','transfer_per_share','share_credit_date_announced']:
            self.assertIsNone(d['fields'][field]['value'])

    def test_explicit_negatives(self):
        d=self.parse('不派发现金红利，不送红股，资本公积金不转增股本。')
        for field in ['gross_cash_per_share','bonus_per_share','transfer_per_share']:
            self.assertEqual(d['fields'][field]['value'],'0')

    def test_shared_unit_compound_clause(self):
        d=self.parse('向全体股东每10股送0.5股、派发现金0.5元（含税；扣税后另计）。')
        self.assertEqual(d['fields']['gross_cash_per_share']['value'],'0.05')
        self.assertEqual(d['fields']['bonus_per_share']['value'],'0.05')

    def test_bonus_and_capital_transfer_separate(self):
        d=self.parse('每10股送红股2股，同时每10股以资本公积金转增3股。')
        self.assertEqual(d['fields']['bonus_per_share']['value'],'0.2')
        self.assertEqual(d['fields']['transfer_per_share']['value'],'0.3')

    def test_listing_is_not_credit_or_cash_payment(self):
        d=self.parse('本次所送（转）的无限售条件流通股的起始交易日为2021年5月20日。')
        self.assertEqual(d['fields']['first_trading_date_announced']['value'],'2021-05-20')
        self.assertIsNone(d['fields']['share_credit_date_announced']['value'])
        self.assertIsNone(d['fields']['cash_pay_date_announced']['value'])

    def test_announced_credit_not_actual_receipt(self):
        d=self.parse('本次所送（转）股于2021年5月20日直接记入股东证券账户。')
        self.assertEqual(d['fields']['share_credit_date_announced']['value'],'2021-05-20')
        self.assertFalse(d['actual_shares_allocated_verified'])

    def test_cash_payment_prose(self):
        d=self.parse('本公司代派的A股股东现金红利将于2021年5月21日通过证券公司直接划入资金账户。')
        self.assertEqual(d['fields']['cash_pay_date_announced']['value'],'2021-05-21')
        self.assertFalse(d['actual_cash_received_verified'])

    def test_single_digit_date_table(self):
        d=self.parse('股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日\nＡ股 2018/6/7 － 2018/6/8 2018/6/8')
        self.assertEqual(d['fields']['cash_pay_date_announced']['value'],'2018-06-08')

    def test_payment_and_listing_columns_distinct(self):
        d=self.parse('股份类别 股权登记日 最后交易日 除权（息）日 新增无限售条件流通股份上市日 现金红利发放日\nＡ股 2020/7/9 － 2020/7/10 2020/7/13 2020/7/10')
        self.assertEqual(d['fields']['cash_pay_date_announced']['value'],'2020-07-10')
        self.assertEqual(d['fields']['first_trading_date_announced']['value'],'2020-07-13')
        self.assertIsNone(d['fields']['share_credit_date_announced']['value'])

    def test_numeric_last_trading_date_not_shifted(self):
        d=self.parse('股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日\nＡ股 2020/7/9 2020/7/10 2020/7/13 2020/7/14')
        self.assertIsNone(d['fields']['cash_pay_date_announced']['value'])

    def test_split_page_is_not_silently_joined(self):
        d=self.parse('每股派发现金红利','0.1元（含税）')
        self.assertIsNone(d['fields']['gross_cash_per_share']['value'])

    def test_taxes_and_fractional_allocation_only_excerpts(self):
        text='持股1个月以内，每10股补缴税款0.15元。尾数相同者系统随机排序派发。'
        d=self.parse(text)
        self.assertTrue(d['tax_allocation_excerpts']);self.assertFalse(d['actual_tax_debit_verified'])
        self.assertNotIn('announced_short_supplement_per_old_share',d)
        self.assertTrue(all(not q['primary_reviewed'] for q in d['tax_allocation_excerpts']))

    def test_quote_offsets_and_no_automatic_primary_review(self):
        text='证券代码：000001\n向全体股东每 10 股派 1.2 元人民币现金（含税）。'
        d=self.parse(text);c=d['candidates']['gross_cash_per_share'][0]
        self.assertEqual(text[c['start']:c['end']],c['quote']);self.assertIn(c['quote'],c['context'])
        self.assertFalse(d['primary_terms_reviewed']);self.assertFalse(c['primary_reviewed'])


if __name__=='__main__':unittest.main()
