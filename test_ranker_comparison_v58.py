"""Thin adapter tests; base v56/v57 source audits have separate regression coverage."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import joblib
import numpy as np
import pandas as pd

import asr_ranker_comparison_v58 as c

DAY = '2026-11-13'
CLOCK = datetime(2026,11,13,10,20,tzinfo=timezone.utc)


class SyntheticModel:
    def __init__(self, column, scale=1):self.column, self.scale = column, scale
    def predict(self, matrix):return matrix[self.column].to_numpy()*self.scale


class ThreeWayMetricsTests(unittest.TestCase):
    def fixture(self):
        rankings = {model: pd.DataFrame(dict(symbol=order, score=[3.,2.,1.])) for model, order in
                    [('asr',['a','b','c']), ('ridge',['b','a','c']), ('asr_ranker_v58',['c','a','b'])]}
        targets = {s:dict(hfq_open_return_5=r, raw_open_return_5=r) for s,r in [('a',.1),('b',.2),('c',.4)]}
        return rankings, targets

    def test_hand_calculated_paired_differences(self):
        rankings, targets = self.fixture()
        result = c.three_way_metrics(rankings, targets, 1)
        self.assertAlmostEqual(result['candidate_minus_asr_mean_hfq_quote_return'], .3)
        self.assertAlmostEqual(result['candidate_minus_ridge_mean_hfq_quote_return'], .2)
        self.assertIsNone(result['qualified_win_rate'])

    def test_missing_candidate_only_leg_blocks_every_model_top_metric(self):
        rankings, targets = self.fixture();targets['c']['hfq_open_return_5'] = None
        result = c.three_way_metrics(rankings, targets, 1)
        self.assertFalse(result['paired_top_k_quotes_ready'])
        for model in result['models'].values():self.assertIsNone(model['top_k_mean_hfq_quote_return'])
        self.assertIsNone(result['candidate_minus_asr_mean_hfq_quote_return'])

    def test_missing_model_rejected(self):
        rankings, targets = self.fixture();del rankings['asr_ranker_v58']
        with self.assertRaisesRegex(ValueError, 'three'):
            c.three_way_metrics(rankings, targets, 1)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack();self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for module in [c, c.candidate, c.base]:stack.enter_context(patch.object(module, 'ROOT', self.root))
        clock = Mock(wraps=datetime);clock.now.return_value = CLOCK
        stack.enter_context(patch.object(c, 'datetime', clock))
        self.git('init','-q');self.git('config','user.email','test@example.invalid');self.git('config','user.name','Synthetic')
        features = ['f0','f1']
        matrix = pd.DataFrame(dict(date=DAY, symbol=['sh600000','sh600001','sh600002'],
            turnover20=1.e8, f0=np.array([1,2,3],dtype='float32'), f1=np.array([3,1,2],dtype='float32')))
        path = self.root/'matrix.parquet';matrix.to_parquet(path,index=False)
        models = {};bundles = {}
        for name, column, scale in [('asr','f0',1),('ridge','f0',-1),('asr_ranker_v58','f1',1)]:
            models[name] = name+'.joblib';bundles[name] = dict(features=features,model=SyntheticModel(column,scale))
            joblib.dump(bundles[name],self.root/models[name])
        old = dict(signal_date=DAY, scope='diagnostic_subset', candidates=3,
            source_generated_at='2026-11-13T08:00:00+00:00',original_requested=5,original_source_failed=2,
            model_sha256={name:c.candidate.sha(self.root/models[name]) for name in ['asr','ridge']},
            common_input=dict(file='matrix.parquet',sha256=c.candidate.sha(path)),rankings={})
        for name, frame in c.score_same_input(matrix,bundles).items():
            if name=='asr_ranker_v58':continue
            path = self.root/(name+'.csv');frame.to_csv(path,index=False)
            old['rankings'][name] = dict(file=path.name,sha256=c.candidate.sha(path))
        self.old = old;self.base_signal='base_signal.json';self.save(self.base_signal,old)
        self.save(c.SPEC,{});self.evaluation='base_evaluation.json';self.save(self.evaluation,{})
        self.commit()
        spec = dict(candidate_model=models['asr_ranker_v58'],top_k=1)
        training = dict(features=features,models={k:v for k,v in models.items() if k!='asr_ranker_v58'})
        base = dict(legacy_signal_records={self.base_signal:c.candidate.sha(self.root/self.base_signal)},model_sha256=old['model_sha256'])
        stack.enter_context(patch.object(c,'load_spec',return_value=(spec,training,base)))
        self.snapshot = dict(records={(DAY,'diagnostic_subset'):old},sessions=[DAY],
            targets={(DAY,'diagnostic_subset'):{s:dict(hfq_open_return_5=None,raw_open_return_5=None) for s in matrix.symbol}},
            observed_at='2026-11-13T08:10:00+00:00',asof_session=DAY)
        stack.enter_context(patch.object(c,'verify_snapshot',return_value=self.snapshot))

    def git(self,*args):return subprocess.check_output(['git',*args],cwd=self.root,stderr=subprocess.PIPE).decode()
    def commit(self):self.git('add','.');self.git('commit','-qm','synthetic')
    def save(self,name,value):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value));return path
    def register(self):
        record=c.register(self.base_signal);self.commit();return record
    def record_path(self):return c.PUB+'/signals/'+DAY+'__diagnostic_subset/record.json'

    def test_committed_three_model_branch_evaluates_pending_without_primary_upgrade(self):
        record = self.register()
        self.assertEqual(set(record['rankings']),{'asr','ridge','asr_ranker_v58'})
        self.assertFalse(record['counts_as_primary_complete_cohort'])
        result = c.evaluate(self.evaluation)
        self.assertEqual(result['signals'][0]['quoted_targets_ready'],0)
        self.assertIsNone(result['signals'][0]['quote_prediction_diagnostics']['candidate_minus_asr_mean_hfq_quote_return'])
        self.assertFalse(result['model_promoted'])

    def test_duplicate_evaluation_rejected(self):
        self.register();c.evaluate(self.evaluation)
        with self.assertRaises(FileExistsError):c.evaluate(self.evaluation)

    def test_uncommitted_record_rejected(self):
        c.register(self.base_signal)
        with self.assertRaises(subprocess.CalledProcessError):c.evaluate(self.evaluation)

    def test_unfinished_registration_blocks_evaluation(self):
        self.register();(self.root/c.PUB/'signals'/'unfinished').mkdir()
        with self.assertRaisesRegex(ValueError,'unfinished'):c.evaluate(self.evaluation)

    def test_candidate_registered_after_entry_cannot_borrow_old_targets(self):
        record=self.register();record['registered_at']='2026-11-16T01:31:00+00:00'
        self.save(self.record_path(),record);self.commit();self.snapshot['sessions'] += ['2026-11-16']
        with self.assertRaisesRegex(ValueError,'after entry'):c.evaluate(self.evaluation)

    def test_committed_modified_score_and_updated_hash_still_rejected(self):
        record=self.register();row=record['rankings']['asr_ranker_v58'];path=self.root/row['file']
        frame=pd.read_csv(path);frame['score'] += 10;frame.to_csv(path,index=False)
        row['sha256']=c.candidate.sha(path);self.save(self.record_path(),record);self.commit()
        with self.assertRaises(AssertionError):c.evaluate(self.evaluation)

    def test_diagnostic_shared_input_cannot_silently_shrink(self):
        matrix=pd.read_parquet(self.root/'matrix.parquet').iloc[:2];matrix.to_parquet(self.root/'matrix.parquet',index=False)
        with self.assertRaisesRegex(ValueError,'Changed evidence'):c.register(self.base_signal)


if __name__=='__main__':unittest.main()
