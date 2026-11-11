"""Exercise wrong-event, tax-law, pagination and certification boundaries offline."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from asr_primary_repair_v34 import ROOT, PUB, prepare_overlay, verify_event, check_collection
from collect_primary_repair_v34 import Collector, checked_spec
from record_primary_repair_v34 import statutory_rates


class PrimaryRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec=checked_spec()
        cls.review=json.loads((PUB/'source_review.json').read_text())
        cls.events={e['index']:e for e in cls.review['events']}
        cls.priors={e['index']:e for e in json.loads((ROOT/'reports_v3/asr_v33/source_review.json').read_text())['events']}
        cls.docs_list=json.loads((PUB/'documents.json').read_text())
        cls.docs={d['announcement_id']:d for d in cls.docs_list}
        for e in cls.priors.values():
            for d in e['documents']:cls.docs.setdefault(d['announcement_id'],d)
        cls.dirs=json.loads((PUB/'directories.json').read_text())
        cls.requests=json.loads((PUB/'requests.json').read_text())

    def reject(self,index,mutation):
        e=deepcopy(self.events[index]);mutation(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.priors[index],self.review['laws'],self.docs)

    def test_complete_population_and_overlay_reproduce_without_network(self):
        with patch.object(socket,'socket',side_effect=AssertionError('No data network')):
            progress,(events,linked,queue,summary),deltas=prepare_overlay()
        self.assertEqual(len(progress),216);self.assertEqual(len(events),216);self.assertEqual(len(linked),2038)
        self.assertEqual(sum(e['associations'] for e in events),770)
        self.assertEqual(summary['source_associations_by_model'],dict(asr=630,ridge=128,tsp_reversal_adapted=12))
        self.assertEqual(summary['review_states'],dict(ISSUER_TERMS_COMPLETE=49,PARTIAL_SOURCE_FIELDS=167))
        self.assertEqual([e['index'] for e in deltas if e['removed_gap_codes']],[114,188])
        self.assertTrue(all(not q['historical_simulation_requires_broker_receipts'] for q in queue))
        self.assertIsNone(summary['qualified_win_rate']);self.assertFalse(summary['new_pnl_computed'])

    def test_four_unknown_cash_fields_remain_unknown(self):
        for i in [21,124,134,202]:
            with self.subTest(index=i):self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value='0'))

    def test_other_period_sources_cannot_supply_target_cash(self):
        for i,value in [(124,'0.15'),(202,'0.11'),(134,'0.056949')]:
            with self.subTest(index=i):self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value=value))

    def test_proposals_cannot_be_promoted_to_implemented_zero(self):
        for i in [21,202]:
            with self.subTest(index=i):self.reject(i,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_proposal_and_other_period_roles_cannot_be_relabelled(self):
        for i in [21,124,134,202]:
            with self.subTest(index=i):self.reject(i,lambda e:e['new_discovery_review'][0].update(role='CURRENT_IMPLEMENTATION_REUSED'))

    def test_issuer_conflict_cannot_be_erased_by_repetition(self):
        self.reject(134,lambda e:e.update(unresolved_gross_amount_conflict=False))
        self.reject(134,lambda e:e['source_conflicts'][0].update(resolved=True))

    def test_unreadable_http200_cannot_be_certified_read(self):
        self.reject(80,lambda e:e.update(all_associated_documents_reviewed=True))
        self.reject(80,lambda e:e['new_discovery_review'][1].update(visual_text_reviewed=True))

    def test_new_source_page_content_cannot_be_shortened(self):
        self.reject(202,lambda e:e['new_discovery_review'][2]['evidence'][0].update(quote='0'))

    def test_tax_rates_are_statutory_not_issuer_quoted(self):
        self.reject(114,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_rounded_supplement_is_not_changed_to_exact_coefficient(self):
        self.reject(114,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.8168682'))
        self.reject(188,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_precision_differences_do_not_authorize_account_rounding(self):
        self.reject(188,lambda e:e['tax_terms'].update(actual_tax_rounding_rule='TRUNCATE_TO_SIX_DECIMALS'))
        for i in [114,188]:
            t=self.events[i]['tax_terms']
            self.assertEqual(Decimal(t['statutory_coefficients']['announced_minus_statutory']['one_month_inclusive']),Decimal('-2E-7'))
            self.assertEqual(Decimal(t['statutory_coefficients']['announced_minus_statutory']['over_one_month_through_one_year_inclusive']),Decimal('-1E-7'))

    def test_statutory_record_date_boundary_is_not_guessed(self):
        for day in ['2013-07-01','2015-09-08']:
            e=deepcopy(self.priors[114]);e['record_date']=day
            with self.assertRaises(AssertionError):statutory_rates(e,self.review['laws'])

    def test_statutory_rate_cannot_be_applied_to_other_investors(self):
        e=deepcopy(self.priors[188]);e['tax_terms']['investor_scope']='QFII'
        with self.assertRaises(AssertionError):statutory_rates(e,self.review['laws'])

    def test_statutory_rate_cannot_be_applied_to_mixed_shares(self):
        e=deepcopy(self.priors[114]);e['fields']['bonus_per_share']['value']='0.4'
        with self.assertRaises(AssertionError):statutory_rates(e,self.review['laws'])
        e=deepcopy(self.priors[207])
        with self.assertRaises(AssertionError):statutory_rates(e,self.review['laws'])

    def test_old_law_long_holding_five_percent_is_not_modern_exemption(self):
        self.reject(188,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0.05'))

    def test_law_source_and_body_tampering_rejected(self):
        for kind in ['source','text']:
            laws=deepcopy(self.review['laws'])
            if kind=='source':laws[0]['source']['sha256']='0'*64
            else:laws[1]['text']=laws[1]['text'].replace('20%','10%')
            with self.assertRaises(AssertionError):statutory_rates(self.priors[114],laws)

    def test_no_initial_withholding_evidence_means_no_applicability(self):
        e=deepcopy(self.priors[114]);e['tax_terms']['initial_withholding_rate']=None
        with self.assertRaises(AssertionError):statutory_rates(e,self.review['laws'])

    def test_public_clauses_do_not_certify_broker_account(self):
        for flag in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(flag=flag):self.reject(114,lambda e:e.update({flag:True}))

    def test_all_initial_requests_count_against_budget(self):
        value=check_collection(self.spec,self.dirs,self.docs_list,self.requests)
        self.assertEqual(value,dict(requests=49,raw_directory_rows=742,unique_directory_rows=740,newly_downloaded_pdfs=9))
        requests=deepcopy(self.requests)
        with self.assertRaises(AssertionError):check_collection(self.spec,self.dirs,self.docs_list,requests[11:])
        with self.assertRaises(AssertionError):check_collection(self.spec,self.dirs,self.docs_list,requests+[requests[-1]]*24)

    def test_selection_cannot_silently_drop_unavailable_or_other_period_source(self):
        with self.assertRaises(AssertionError):check_collection(self.spec,self.dirs,self.docs_list[1:],self.requests)

    def test_complete_directories_retain_exact_duplicate_rows(self):
        dirs=deepcopy(self.dirs);dirs[0]['exact_duplicate_rows']=[]
        with self.assertRaises(AssertionError):check_collection(self.spec,dirs,self.docs_list,self.requests)

    def test_repeated_first_page_is_rejected_even_when_row_total_matches(self):
        event=dict(index=0,symbol='sz000001',query_start='2020-01-01',query_end='2020-12-31')
        collector=Collector.__new__(Collector);collector.budget=self.spec['collection']
        rows=[dict(announcementId=str(i),secCode='000001',announcementTime=1577923200000,
                   adjunctUrl='finalpage/2020-01-02/'+str(i)+'.PDF',announcementTitle='利润分配方案') for i in range(30)]
        with tempfile.TemporaryDirectory(dir=PUB) as temp:
            first=Path(temp)/'first.json';first.write_text(json.dumps(dict(totalAnnouncement=60,announcements=rows)))
            collector.request=lambda *args,**kwargs:first
            with self.assertRaisesRegex(AssertionError,'Repeated directory page'):collector.directory(event,'org')

    def test_no_change_to_original_orders_model_or_ratios(self):
        checked_spec()  # Covers all24 frozen hashes, including original bundle and coverage.
        for i,e in self.events.items():
            self.assertEqual({k:e['fields'][k] for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share']},
                             {k:self.priors[i]['fields'][k] for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share']})


if __name__=='__main__':unittest.main()
