"""Coverage boundaries: version history must never become extra market samples."""
import unittest
from unittest.mock import patch

import pandas as pd

from asr_coverage_v18 import add_history, coverage_rows, identity, latest, counts
from audit_asr_coverage_v18 import original_history, due_before_cutoff


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(account='asr__5bps',batch_id=1,symbol='sz000001',ex_date='2014-05-09')
        self.index = {identity(self.target):[]}

    def case(self, **fields):
        return dict(account='asr__5bps',symbol='sz000001',batch_ids=[1],case_id='isolated_0',
                    mode='isolated',status='PASS_LEGACY_CASH_SCENARIO_ONLY',**fields)

    def put(self, case=None, version=15, artifact='cases.json'):
        add_history(self.index,self.target,version,artifact,case or self.case())
        return self.index[identity(self.target)]

    def test_isolated_cohort_are_one_association(self):
        hs = self.put();c = self.case();c.update(case_id='cohort_0',mode='cohort');self.put(c)
        state,current = latest(hs,'PROVIDER_CANDIDATE_ONLY')
        f = pd.DataFrame([dict(symbol='sz000001',ex_date='2014-05-09',state=state,date_primary_verified=True)])
        self.assertEqual(len(current),2);self.assertEqual(counts(f)['associations'],1)

    def test_repeated_versions_keep_history_not_samples(self):
        hs = self.put(version=16);self.put(version=17,artifact='new.json')
        state,current = latest(hs,'PRIMARY_DATES_ONLY')
        self.assertEqual((len(hs),len(current),current[0]['version']), (2,1,17))
        self.assertEqual(state,'LOCAL_SCENARIO_PASS')

    def test_latest_rejection_cannot_be_hidden_by_earlier_pass(self):
        hs = self.put();c = self.case();c.update(status='REJECTED',reason='Missing tax basis')
        self.put(c,version=17,artifact='new.json')
        self.assertEqual(latest(hs,'PRIMARY_DATES_ONLY')[0],'EXPLICIT_REJECTION')

    def test_newer_contract_is_not_a_replay(self):
        hs = self.put();c = self.case();c.update(status='CONTRACT_ONLY_BLOCKED')
        self.put(c,version=17,artifact='contract.json')
        state,current = latest(hs,'PRIMARY_DATES_ONLY')
        self.assertEqual(state,'LOCAL_SCENARIO_PASS');self.assertEqual(current[0]['version'],15)

    def test_old_conflict_not_masked_by_newer_result(self):
        hs = self.put();c = self.case();c.update(case_id='cohort_0',status='REJECTED',reason='Conflict')
        self.put(c);self.put(version=17,artifact='new.json')
        with self.assertRaisesRegex(ValueError,'Conflicting'): latest(hs,'PRIMARY_DATES_ONLY')

    def test_contract_and_primary_dates_never_promote_to_pass(self):
        self.assertEqual(latest([],'PRIMARY_DATES_ONLY'),('PRIMARY_DATES_ONLY',[]))
        c = self.case();c.update(status='CONTRACT_ONLY_BLOCKED');hs = self.put(c)
        self.assertEqual(latest(hs,'PRIMARY_DATES_ONLY')[0],'CONTRACT_ONLY')

    def test_case_outside_canonical_population_rejected(self):
        with self.assertRaisesRegex(ValueError,'outside'): add_history({},self.target,15,'cases.json',self.case())

    def test_wrong_account_and_batch_rejected(self):
        for changes in [dict(account='ridge__5bps'),dict(batch_ids=[2])]:
            c = self.case();c.update(changes)
            with self.assertRaises(ValueError): self.put(c)

    def test_duplicate_reference_rejected(self):
        self.put()
        with self.assertRaisesRegex(ValueError,'Duplicate'): self.put()

    def test_exchange_fixture_or_unknown_pass_not_promoted(self):
        for status in ['FIXED_PHYSICAL_EXCHANGE_FIXTURE_ONLY','PASS_UNVERIFIED_NEW_KIND']:
            c = self.case();c.update(status=status)
            with self.assertRaisesRegex(ValueError,'Unknown case status'): self.put(c)

    def test_unknown_date_flag_not_truthy_primary_evidence(self):
        for value in [None,float('nan'),'False']:
            f = pd.DataFrame([dict(primary_event_verified=value,record_date_primary_verified_v12=False,identity_primary_verified_v13=False)])
            with self.assertRaisesRegex(ValueError,'Unknown evidence flag'): coverage_rows(f,{})

    def test_independent_reader_rejects_wrong_batch_reference(self):
        c = self.case();c['target_indices'] = [0];c['batch_ids'] = [2]
        def fake_read(name):
            if name.endswith('asr_v14_cash_settlement.json'): return dict(targets=[self.target])
            if name == 'reports_v3/asr_v14/cases.json': return [c]
            return dict(targets=[]) if name.startswith('research/') else []
        with patch('audit_asr_coverage_v18.read',side_effect=fake_read):
            with self.assertRaises(AssertionError): original_history()

    def test_missing_or_future_due_date_is_not_overdue(self):
        for day in ['',None,float('nan'),'2026-10-23','2026-10-26']:
            self.assertFalse(due_before_cutoff(False,day,'2026-10-23'))
        self.assertTrue(due_before_cutoff(False,'2026-10-22','2026-10-23'))
        self.assertFalse(due_before_cutoff(True,'2026-10-22','2026-10-23'))


if __name__ == '__main__': unittest.main()
