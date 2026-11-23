"""Date-profile integration and legacy seal preservation with synthetic inputs only."""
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

import asr_comparison_v56 as c
import asr_daily_source_v56 as d
import test_comparison_v55 as old_tests

DAY='2026-11-16'
CLOCK=datetime(2026,11,16,8,10,tzinfo=timezone.utc)


class V55RulesStillApply(old_tests.ComparisonTests):
    def setUp(self):
        switch=patch.object(old_tests,'c',c);switch.start();self.addCleanup(switch.stop)


class SyntheticPredictor:
    def __init__(self,scale):self.scale=scale
    def predict(self,matrix):return matrix['f0'].to_numpy()*self.scale


class DailyComparisonTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.pub=self.root/'reports_v3/asr_comparison_v56'
        self.spec_path=self.root/'research/asr_v56_comparison.json'
        for name,value in [('ROOT',self.root),('PUB',self.pub),('SPEC',self.spec_path)]:
            self.stack.enter_context(patch.object(c,name,value))
        clock=Mock(wraps=datetime);clock.now.return_value=CLOCK
        self.stack.enter_context(patch.object(c,'datetime',clock))
        self.git('init','-q');self.git('config','user.email','synthetic@example.invalid');self.git('config','user.name','Synthetic test')
        self.save('research/asr_v56_comparison.json',{})
        self.models={};hashes={}
        for name,scale in [('asr',1),('ridge',-1)]:
            path=self.root/'data_research/models'/(name+'.joblib');path.parent.mkdir(parents=True,exist_ok=True)
            joblib.dump(dict(features=['f0','f1'],model=SyntheticPredictor(scale)),path)
            self.models[name]=dict(file=str(path.relative_to(self.root)));hashes[name]=c.sha(path)
        self.profile=dict(phase='v56-daily-fixed-cohort-source-profile',models=self.models,
            max_runs_per_date=2,frozen_sha256={'asr_daily_source_v56.py':'synthetic-implementation',
                **{self.models[name]['file']:digest for name,digest in hashes.items()}})
        self.save(d.PROFILE,self.profile)
        self.source_path='research/asr_daily_contracts/'+DAY+'/baostock_v56.json'
        self.source=dict(self.profile,phase=d.PHASE,signal_date=DAY,profile_file=d.PROFILE,
            profile_sha256=c.sha(self.root/d.PROFILE),prepared_at='2026-11-16T07:55:00+00:00')
        self.save(self.source_path,self.source);self.commit();registration=self.git('rev-parse','HEAD').strip()
        self.spec=dict(models=self.models,model_sha256=hashes,top_k=20,legacy_signal_records={},legacy_markets={},
            source_profiles={d.PHASE:dict(implementation='asr_daily_source_v56.py',sha256='synthetic-implementation',scope='primary_source_complete')},
            observation_specs={d.PHASE:dict(daily_profile=d.PROFILE,sha256=c.sha(self.root/d.PROFILE))})
        self.stack.enter_context(patch.object(c,'load_spec',return_value=(self.spec,'synthetic-comparison-commit')))
        matrix=pd.DataFrame(dict(symbol=['sh600000','sz000001'],date=DAY,turnover20=1.e8,
            f0=np.array([1,2],dtype='float32'),f1=np.array([3,4],dtype='float32')))
        feature=self.root/'data_research/capture/features.parquet';feature.parent.mkdir(parents=True)
        matrix.to_parquet(feature,index=False)
        common=dict(file=str(feature.relative_to(self.root)),sha256=c.sha(feature))
        capture_dir=self.root/'reports_v3/daily'/DAY/'fixture';capture_dir.mkdir(parents=True)
        rankings={}
        for name,scale in [('asr',1),('ridge',-1)]:
            path=capture_dir/(name+'_ranking.csv')
            matrix[['date','symbol','turnover20']].assign(score=matrix.f0*scale).sort_values(['score','symbol'],ascending=[False,True]).to_csv(path,index=False)
            rankings[name]=dict(file=str(path.relative_to(self.root)),sha256=c.sha(path),common_input_sha256=common['sha256'],model_sha256=hashes[name])
        benchmark=self.save('data_research/capture/benchmark.json',dict(rows=[[DAY,'100']]))
        outcomes=[]
        for symbol in matrix.symbol:
            path=self.root/'data_research/capture'/(symbol+'.parquet')
            pd.DataFrame(dict(date=[DAY],open=[100],raw_open=[10],volume=[1000])).to_parquet(path,index=False)
            outcomes.append(dict(symbol=symbol,ok=True,bars_file=str(path.relative_to(self.root)),bars_sha256=c.sha(path)))
        self.save(str((capture_dir/'outcomes.json').relative_to(self.root)),outcomes)
        self.capture_path=str((capture_dir/'capture.json').relative_to(self.root))
        evidence=[benchmark,capture_dir/'outcomes.json',*[self.root/r['bars_file'] for r in outcomes]]
        self.capture=dict(phase=d.PHASE,signal_date=DAY,registration_commit=registration,source_spec=self.source_path,
            spec_sha256=c.sha(self.root/self.source_path),started_at='2026-11-16T07:59:00+00:00',
            generated_at='2026-11-16T08:00:00+00:00',finished_at='2026-11-16T08:00:02+00:00',
            full_pool_capture_complete=True,rankings_generated=True,universe_scope='FIXED_SYNTHETIC_COHORT',
            common_input=common,rankings=rankings,requested=2,source_failed=0,
            evidence_sha256={str(path.relative_to(self.root)):c.sha(path) for path in evidence})
        self.save(self.capture_path,self.capture);self.commit()

    def git(self,*args):return subprocess.check_output(['git',*args],cwd=self.root,stderr=subprocess.PIPE).decode()
    def commit(self):self.git('add','.');self.git('commit','-qm','synthetic fixture')
    def save(self,name,value):
        path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');return path
    def register(self):return c.register_signal(self.capture_path,self.source_path)
    def observe(self):return c.observe_capture(self.capture_path)
    def flow(self):
        record=self.register();self.commit();market=self.observe();self.commit();result=c.evaluate(market)
        return record,market,json.loads(result.read_text())

    def test_committed_daily_capture_registers_observes_and_evaluates_pending(self):
        record,_,result=self.flow()
        self.assertFalse(record['full_current_exchange_universe'])
        self.assertEqual(record['universe_scope'],'FIXED_SYNTHETIC_COHORT')
        self.assertEqual(result['signals'][0]['status'],'WAIT_FUTURE_SESSIONS')
        self.assertEqual(result['primary_schedule']['primary_captured_days'],1)
        self.assertIsNone(result['qualified_win_rate']);self.assertFalse(result['model_promotion_allowed'])

    def test_legacy_signal_is_retained_separately_and_cannot_set_primary_anchor(self):
        record=self.register()
        legacy='reports_v3/legacy/fixture__diagnostic_subset/record.json'
        directory=self.root/legacy;directory.parent.mkdir(parents=True)
        original=self.pub/'signals'/(DAY+'__primary_source_complete')
        (directory.parent/'source_capture.json').write_bytes((original/'source_capture.json').read_bytes())
        self.save(legacy,dict(record,scope='diagnostic_subset'))
        self.spec['legacy_signal_records'][legacy]=c.sha(directory);self.commit()
        market=self.observe();self.commit();result=json.loads(c.evaluate(market).read_text())
        self.assertEqual(len(result['signals']),2)
        self.assertEqual({r['scope'] for r in result['signals']},{'diagnostic_subset','primary_source_complete'})
        self.assertEqual(result['primary_schedule']['primary_captured_days'],1)
        directory.write_text(directory.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'Changed evidence'):c.evaluate(market)

    def test_changed_daily_budget_and_contract_date_are_rejected_before_registration(self):
        for changed,message in [({'max_runs_per_date':3},'rules differ'),({'signal_date':'2026-11-17'},'date/phase')]:
            source=dict(self.source,**changed);self.save(self.source_path,source);self.commit()
            capture=dict(self.capture,spec_sha256=c.sha(self.root/self.source_path),registration_commit=self.git('rev-parse','HEAD').strip())
            self.save(self.capture_path,capture);self.commit()
            with self.assertRaisesRegex(ValueError,message):self.register()
        self.assertFalse((self.pub/'signals').exists())

    def test_source_contract_prepared_after_capture_is_rejected(self):
        self.save(self.source_path,dict(self.source,prepared_at='2026-11-16T08:01:00+00:00'));self.commit()
        capture=dict(self.capture,spec_sha256=c.sha(self.root/self.source_path),registration_commit=self.git('rev-parse','HEAD').strip())
        self.save(self.capture_path,capture);self.commit()
        with self.assertRaisesRegex(ValueError,'prepared after capture'):self.register()

    def test_source_outcomes_cannot_be_changed_into_additional_coverage(self):
        path=(self.root/self.capture_path).with_name('outcomes.json');path.write_text('[]');self.commit()
        with self.assertRaisesRegex(ValueError,'Changed original source outcomes'):self.observe()

    def test_uncommitted_market_is_rejected_before_any_evaluation_output(self):
        self.register();self.commit();market=self.observe()
        with self.assertRaises(subprocess.CalledProcessError):c.evaluate(market)
        self.assertFalse((self.pub/'evaluations').exists())

    def test_mutated_observation_time_or_symbol_map_cannot_create_targets(self):
        self.register();self.commit();market=self.observe();payload=json.loads(market.read_text())
        for changed,message in [({'observed_at':'2026-11-16T08:01:00+00:00'},'observation time'),({'bars':{}},'Market symbols')]:
            market.write_text(json.dumps(dict(payload,**changed)));self.commit()
            with self.assertRaisesRegex(ValueError,message):c.evaluate(market)
            self.assertFalse((self.pub/'evaluations').exists())

    def test_duplicate_evaluation_preserves_existing_outputs(self):
        _,market,_=self.flow()
        files={str(path):c.sha(path) for path in (self.pub/'evaluations').rglob('*') if path.is_file()}
        with self.assertRaises(FileExistsError):c.evaluate(market)
        self.assertEqual(files,{str(path):c.sha(path) for path in (self.pub/'evaluations').rglob('*') if path.is_file()})

    def test_source_bar_hash_must_belong_to_original_capture(self):
        self.register();self.commit();market=self.observe();payload=json.loads(market.read_text())
        row=next(iter(payload['bars'].values()));row['sha256']='0'*64
        market.write_text(json.dumps(payload));self.commit()
        with self.assertRaisesRegex(ValueError,'Market symbols'):c.evaluate(market)


if __name__=='__main__':unittest.main()
