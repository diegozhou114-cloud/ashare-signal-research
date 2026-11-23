"""Exercise table-proof rejection, settlement conservation and old policy parity."""
from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
from unittest.mock import patch
import unittest

import physical_replay_v45 as current
import test_physical_replay_v37 as old_tests
import test_transfer_settlement_v44 as prior
from transfer_settlement_v44 import validate_transfer as old_validate_transfer
from transfer_settlement_v45 import TABLE_METHOD, TransferSimulationLedger, validate_transfer


def table_event():
    e=prior.transfer()
    def ref(quote,page=1):
        return dict(announcement_id='implementation',source_file='fixture.pdf',source_sha256=e['primary_sha256'],
                    page=page,start=0,end=len(quote),quote=quote)
    e['zero_bonus_certification']=dict(method=TABLE_METHOD,symbol=e['symbol'],implementation_source_id='implementation',
        source_review_sha256=e['source_review_sha256'],supplement_review_sha256='c'*64,
        literal_bonus_cell='0',bonus_column='送股',total_row_label='三、股份总数',blank_is_zero=False,dash_is_zero=False,
        header_evidence=ref('数量 比例 发行新股 送股 公积金转股 其他 小计 数量 比例'),
        total_row_evidence=ref('三、股份总数 1000 100% 0 0 500 0 500 1500 100%',2))
    return e


class ExistingPolicyCases(old_tests.ExistingPolicyCases):
    def setUp(self):
        self.switch=patch.object(old_tests,'current',current);self.switch.start();super().setUp()

    def tearDown(self):
        super().tearDown();self.switch.stop()


class ExistingMixedCases(old_tests.MixedCases):
    def setUp(self):
        self.patches=[patch.object(old_tests,'current',current),patch.object(old_tests,'MixedSimulationLedger',TransferSimulationLedger)]
        for p in self.patches:p.start()

    def tearDown(self):
        for p in reversed(self.patches):p.stop()


class TableCases(prior.TransferCases):
    def setUp(self):
        self.patches=[patch.object(prior,'current',current),patch.object(prior,'TransferSimulationLedger',TransferSimulationLedger),
                      patch.object(prior,'validate_transfer',validate_transfer)]
        for p in self.patches:p.start()

    def tearDown(self):
        for p in reversed(self.patches):p.stop()

    def prepare(self,event=None,cash=()):
        return super().prepare(event or table_event(),cash)

    def test_table_zero_is_explicitly_new_evidence_scope(self):
        e=table_event()
        self.assertTrue(validate_transfer(e)['literal_mixed_coefficients'])
        with self.assertRaises(ValueError):old_validate_transfer(e)
        self.assertTrue(validate_transfer(prior.transfer())['literal_mixed_coefficients'])

    def test_blank_dash_nonzero_or_missing_header_never_certify_zero(self):
        for kind in ['blank','dash','nonzero','missing_header','missing_total','inference']:
            e=table_event();p=e['zero_bonus_certification']
            if kind in ['blank','dash','nonzero']:
                q=p['total_row_evidence']['quote'].split();q[4]={'blank':'','dash':'—','nonzero':'1'}[kind]
                p['total_row_evidence']['quote']=' '.join(q);p['total_row_evidence']['end']=len(p['total_row_evidence']['quote'])
            elif kind=='missing_header':p['header_evidence']={}
            elif kind=='missing_total':p['total_row_evidence']={}
            else:p['blank_is_zero']=True
            with self.subTest(kind=kind),self.assertRaises(ValueError):validate_transfer(e)

    def test_other_issuer_source_page_or_review_never_certifies_zero(self):
        for kind in ['symbol','source','implementation','review','supplement','page','offset','column']:
            e=table_event();p=e['zero_bonus_certification']
            if kind=='symbol':p['symbol']='sz999999'
            elif kind=='source':p['total_row_evidence']['source_sha256']='d'*64
            elif kind=='implementation':p['header_evidence']['announcement_id']='other'
            elif kind=='review':p['source_review_sha256']='d'*64
            elif kind=='supplement':p['supplement_review_sha256']='bad'
            elif kind=='page':p['total_row_evidence']['page']=4
            elif kind=='offset':p['total_row_evidence']['end']+=1
            else:p['bonus_column']='公积金转股'
            with self.subTest(kind=kind),self.assertRaises(ValueError):validate_transfer(e)

    def test_all_four_new_adapters_match_independent_source_unit_transcription(self):
        from run_asr_physical_v45 import new_events,PUB
        actual=new_events(json.loads((PUB/'source_review.json').read_text()))
        expected=[(0,'.16','0','0','.152','.024','.008'),(20,'.7','0','1','.665','.105','.035'),
                  (21,'.25','0','1','.2375','.0375','.0125'),(23,'.2','0','0','.19','.03','.01')]
        keys=['cash_per_share','bonus_per_share','transfer_per_share','announced_net_cash_per_share',
              'announced_short_supplement_per_old_share','announced_medium_supplement_per_old_share']
        self.assertEqual([e['source_index'] for e in actual],[e[0] for e in expected])
        for e,w in zip(actual,expected):self.assertEqual([D(e[k]) for k in keys],[D(v) for v in w[1:]])
        self.assertTrue(all('supplement_derivation' in e for e in actual if e['source_index'] in [0,23]))

    def test_executor_only_changes_header_and_ledger_import(self):
        r=Path(__file__).resolve().parent
        expected=(r/'physical_replay_v37.py').read_text().replace(
            '# v37: v36 policy preserved; literal mixed short-domain settlement added.',
            '# v45: v37 executor preserved; explicit implementation-table zero evidence.').replace(
            'from mixed_settlement_v37 import MixedSimulationLedger as SimulationLedger',
            'from transfer_settlement_v45 import TransferSimulationLedger as SimulationLedger')
        self.assertEqual((r/'physical_replay_v45.py').read_text(),expected)


if __name__=='__main__':unittest.main(verbosity=2)
