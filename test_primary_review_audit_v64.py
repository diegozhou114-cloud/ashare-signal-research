import unittest

from research.verify_primary_review_v64 import boundary, check_tables


class IndependentBoundaryTests(unittest.TestCase):
    def test_advertised_deadline_rejected(self):
        for text in ('争取2013年9月27日复牌', '预计2013年9月27日复牌', '最迟2013年9月27日复牌'):
            with self.assertRaisesRegex(ValueError, 'Unconfirmed'):
                boundary(text, '2013-09-27', '复牌')

    def test_other_date_does_not_prove_bound(self):
        with self.assertRaisesRegex(ValueError, 'date mismatch'):
            boundary('自2013年8月29日起继续停牌', '2013-08-28', '停牌')


class PreservationTests(unittest.TestCase):
    def setUp(self):
        self.review = {'reviewed_dates': [dict(symbol='sz000661', exact_date='2013-05-20', claims=[dict(claim_id='c1')])]}
        self.original = [dict(symbol='sz000661', exact_date='2013-05-20', current_evidence_state='UNKNOWN_EXACT_DATE_REASON')]
        self.inventory = [dict(self.original[0], reviewed_primary_state='PRIMARY_REVIEWED_BOUNDED_SUSPENSION',
            review_progress='BOUNDED_PROOF', new_claim_ids='c1', usable_for_original_signal='False', fills_created='False')]
        self.old_legs = [dict(symbol='sz000661', exact_benchmark_date='2013-05-20', leg=leg,
                             selected_by='asr|ridge', leg_status=status) for leg, status in
                         [('entry', 'EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE'),
                          ('exit', 'EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE'),
                          ('entry', 'QUOTE_PRESENT_EXECUTION_UNVERIFIED')]]
        self.legs = [dict(old, reviewed_primary_state=state, required_execution_constraint=action,
                         fills_created='False', selection_changed='False') for old, state, action in zip(
            self.old_legs,
            ['PRIMARY_REVIEWED_BOUNDED_SUSPENSION']*2+['ORIGINAL_LEG_STATE_RETAINED'],
            ['REJECT_ENTRY_NO_FILL', 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION', 'ORIGINAL_LEG_STATE_RETAINED'])]
        self.provider = {('sz000661', '2013-05-20'): dict(provider_status='PROVIDER_REPORTED_NO_TRADE')}

    def verify(self):
        return check_tables(self.review, self.original, self.old_legs, self.inventory, self.legs, self.provider)

    def test_missing_entry_exit_and_present_quote_are_distinct(self):
        states, actions = self.verify()
        self.assertEqual(states['PRIMARY_REVIEWED_BOUNDED_SUSPENSION'], 1)
        self.assertEqual(len(actions), 3)

    def test_dropped_leg_is_not_improved_coverage(self):
        self.legs.pop()
        with self.assertRaisesRegex(ValueError, 'denominator'): self.verify()

    def test_reordered_legs_rejected(self):
        self.legs.reverse()
        with self.assertRaisesRegex(ValueError, 'Original leg'): self.verify()

    def test_changed_model_selection_rejected(self):
        self.legs[0]['selected_by'] = 'ridge'
        with self.assertRaisesRegex(ValueError, 'Original leg'): self.verify()

    def test_changed_old_state_rejected(self):
        self.inventory[0]['current_evidence_state'] = 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'
        with self.assertRaisesRegex(ValueError, 'Original inventory'): self.verify()

    def test_false_fill_rejected(self):
        self.legs[1]['fills_created'] = 'True'
        with self.assertRaisesRegex(ValueError, 'execution constraint'): self.verify()

    def test_quote_cannot_inherit_missing_bar_constraint(self):
        self.legs[2]['required_execution_constraint'] = 'REJECT_ENTRY_NO_FILL'
        with self.assertRaisesRegex(ValueError, 'execution constraint'): self.verify()

    def test_provider_conflict_rejected(self):
        self.provider[('sz000661', '2013-05-20')]['provider_status'] = 'PROVIDER_REPORTED_TRADING_PRICE_STILL_MISSING'
        with self.assertRaisesRegex(ValueError, 'Provider conflict'): self.verify()

    def test_prior_primary_proof_cannot_be_overwritten(self):
        self.original[0]['current_evidence_state'] = 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE'
        self.inventory[0]['current_evidence_state'] = 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE'
        with self.assertRaisesRegex(ValueError, 'Prior evidence'): self.verify()


if __name__ == '__main__':
    unittest.main()
