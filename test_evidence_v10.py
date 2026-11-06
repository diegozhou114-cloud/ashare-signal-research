import unittest
from asr_evidence_v10 import known_delisting_period,entitlement_bounds

class EvidenceTests(unittest.TestCase):
    def test_future_publication_cannot_block_past_entry(self):
        c=dict(delisting_period_start='2025-01-01',delisting_period_last='2025-02-01',delisting_period_published_date='2025-01-20')
        self.assertFalse(known_delisting_period(c,'2025-01-05','2025-01-06'))
    def test_same_day_publication_without_clock_is_not_known(self):
        c=dict(delisting_period_start='2025-01-01',delisting_period_last='2025-02-01',delisting_period_published_date='2025-01-05')
        self.assertFalse(known_delisting_period(c,'2025-01-05','2025-01-06'))
    def test_known_next_day_start_is_blocked(self):
        c=dict(delisting_period_start='2025-01-06',delisting_period_last='2025-02-01',delisting_period_published_date='2025-01-04')
        self.assertTrue(known_delisting_period(c,'2025-01-05','2025-01-06'))
        self.assertFalse(known_delisting_period(c,'2025-02-01','2025-02-02'))
    def test_unknown_is_not_invented_period(self):
        self.assertFalse(known_delisting_period({},'2025-01-05','2025-01-06'))
    def event(self):
        return dict(primary_verified=True,gross_cash_per_share='.25',announced_initial_cash_per_share_for_natural_person='.2275',bonus_shares_per_share='.2',capital_transfer_shares_per_share='0',short_term_total_tax_rate='.20')
    def test_bonus_tax_base_includes_share_nominal(self):
        x=entitlement_bounds(1000,self.event())
        self.assertEqual(x['gross_cash_cny'],'250.00')
        self.assertEqual(x['announced_initial_pay_cash_cny'],'227.50')
        self.assertEqual(x['short_term_additional_tax_reserve_cny'],'67.50')
        self.assertEqual(x['short_term_economic_cash_after_total_tax_cny'],'160.00')
        self.assertEqual(x['resulting_share_lower'],1200)
    def test_fraction_does_not_become_false_allocation(self):
        e=self.event()|dict(bonus_shares_per_share='0',capital_transfer_shares_per_share='.9989711')
        x=entitlement_bounds(1000,e)
        self.assertEqual((x['resulting_share_lower'],x['resulting_share_upper']),(1998,1999))
        self.assertTrue(x['fractional_allocation_unknown'])
    def test_reject_fractional_synthetic_input(self):
        for q in [0,-1,'1.1','NaN']:
            with self.assertRaises(ValueError):entitlement_bounds(q,self.event())
    def test_reject_unverified_action(self):
        with self.assertRaises(ValueError):entitlement_bounds(1000,self.event()|dict(primary_verified=False))

if __name__=='__main__':unittest.main()
