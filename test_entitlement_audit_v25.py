"""Adversarial unit/quote/clock/promotion checks against the independent audit."""
from copy import deepcopy
import unittest

from asr_entitlement_terms_v25 import parse_terms
from audit_asr_entitlement_terms_v25 import verify_candidate,verify_state


class AuditTests(unittest.TestCase):
    def candidate(self,text,field='gross_cash_per_share'):
        d=dict(announcement_id='1',symbol='sz000001',title='权益分派实施公告',file='source.pdf',
            sha256='sourcehash',text_file='text.json',text_sha256='texthash')
        c=deepcopy(parse_terms(d,[text])['candidates'][field][0])
        return c,[text]

    def test_real_semantic_quote_can_pass(self):
        c,pages=self.candidate('向全体股东每10股派1.20元人民币现金（含税）。')
        verify_candidate('gross_cash_per_share',c,pages)

    def test_unit_tampering_rejected(self):
        c,pages=self.candidate('每10股派1.2元（含税）。');c['unit_shares']=1
        with self.assertRaises(AssertionError):verify_candidate('gross_cash_per_share',c,pages)

    def test_value_tampering_rejected(self):
        c,pages=self.candidate('每10股派1.2元（含税）。');c['value']='1.2'
        with self.assertRaises(AssertionError):verify_candidate('gross_cash_per_share',c,pages)

    def test_source_quote_tampering_rejected(self):
        c,pages=self.candidate('每10股派1.2元（含税）。');c['quote']=c['quote'].replace('1.2','1.3')
        with self.assertRaises(AssertionError):verify_candidate('gross_cash_per_share',c,pages)

    def test_automatic_primary_review_rejected(self):
        c,pages=self.candidate('每10股派1.2元（含税）。');c['primary_reviewed']=True
        with self.assertRaises(AssertionError):verify_candidate('gross_cash_per_share',c,pages)

    def test_unknown_cannot_become_zero(self):
        state=dict(status='UNIQUE_UNREVIEWED',value='0',values=['0'],primary_reviewed=False)
        with self.assertRaises(AssertionError):verify_state(state,[])

    def test_conflict_cannot_pick_one_value(self):
        candidates=[dict(value='0.4',eligible_candidate=True),dict(value='0.3980785',eligible_candidate=True)]
        state=dict(status='UNIQUE_UNREVIEWED',value='0.4',values=['0.4'],primary_reviewed=False)
        with self.assertRaises(AssertionError):verify_state(state,candidates)

    def test_listing_cannot_be_relabelled_credit(self):
        c,pages=self.candidate('本次所送（转）股的起始交易日为2021年5月20日。','first_trading_date_announced')
        with self.assertRaises(AssertionError):verify_candidate('share_credit_date_announced',c,pages)

    def test_b_share_cannot_become_a_share_amount(self):
        c,pages=self.candidate('B股每股现金红利0.2元（含税）。')
        c['eligible_candidate']=True;c['exclusion_reason']=None
        with self.assertRaises(AssertionError):verify_candidate('gross_cash_per_share',c,pages)

    def test_explicit_negative_cannot_be_positive_statement(self):
        c,pages=self.candidate('不以公积金转增股本。','transfer_per_share')
        verify_candidate('transfer_per_share',c,pages)
        c['quote']=c['quote'].replace('不以','以');pages=[c['quote']];c['start']=0;c['end']=len(c['quote'])
        c['context']=c['quote'];c['context_start']=0;c['context_end']=c['end']
        with self.assertRaises(AssertionError):verify_candidate('transfer_per_share',c,pages)

    def test_payment_and_listing_date_swap_rejected(self):
        text='股份类别 股权登记日 最后交易日 除权（息）日 新增无限售条件流通股份上市日 现金红利发放日\nＡ股 2020/7/9 － 2020/7/10 2020/7/13 2020/7/10'
        c,pages=self.candidate(text,'cash_pay_date_announced');c['value']='2020-07-13'
        with self.assertRaises(AssertionError):verify_candidate('cash_pay_date_announced',c,pages)


if __name__=='__main__':unittest.main()
