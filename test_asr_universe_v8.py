"""Offline boundaries: missing evidence, historical identity, causality and cache parity."""
import json
from io import StringIO
import gzip
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from asr_universe_v8 import FIELDS, normalize, checked_query, source_lock, connection_failure, cached_price, collect
from asr_subset_v8 import merge_factors
from asr_replay_v8 import feature_rows, feature_job, top_predictions, paired_bootstrap, load_spec
from asr_reference_ingest import sha
from asr_screen_v8 import checked_feature_records, ROOT, SPEC
from audit_asr_v8 import assert_scores
from feature_engine import make_features


def fixture(n=360):
    dates=pd.bdate_range('2020-01-01',periods=n)
    rng=np.random.default_rng(83);c=10*np.exp(rng.normal(0,.01,n).cumsum())
    b=pd.DataFrame(dict(date=dates,open=c*.999,high=c*1.02,low=c*.98,close=c,
        volume=np.full(n,10000000.),amount=c*10000000.,candidate_interval=True,
        source_row_valid=True,is_st=False,is_suspended=False))
    return b,dates


class TestEvidence(unittest.TestCase):
    def setUp(self):
        self.identity=dict(symbol='sh600036',candidate_from='2020-01-02',candidate_until_exclusive='2020-01-06')
        self.raw=dict(fields=FIELDS.split(','),rows=[['2020-01-02','sh.600036','10','11','9','10','9','1000','10000','1','0'],
            ['2020-01-03','sh.600036','10','11','9','10','10','1000','10000','1',''],
            ['2020-01-06','sh.600036','10','11','9','10','10','1000','10000','1','1']])
        self.factors=dict(fields=['code','dividOperateDate','backAdjustFactor'],
                          rows=[['sh.600036','2020-01-03','2']])

    def test_no_future_factor_backfill(self):
        b=normalize(self.raw,self.factors,self.identity)
        self.assertTrue(pd.isna(b.adjust_factor.iloc[0]));self.assertEqual(b.close.iloc[1],20)

    def test_unknown_st_stays_unknown(self):
        b=normalize(self.raw,self.factors,self.identity)
        self.assertTrue(pd.isna(b.is_st.iloc[1]));self.assertEqual(b.is_st.iloc[2],True)

    def test_identity_end_exclusive_and_no_pit_promotion(self):
        b=normalize(self.raw,self.factors,self.identity)
        self.assertEqual(b.candidate_interval.tolist(),[True,True,False])
        self.assertTrue(pd.isna(b.pit_eligible.iloc[0]));self.assertIs(b.pit_eligible.iloc[2],False)

    def test_duplicate_dates_rejected(self):
        self.raw['rows'].append(self.raw['rows'][0])
        with self.assertRaises(ValueError):normalize(self.raw,self.factors,self.identity)

    def test_wrong_code_rejected(self):
        self.raw['rows'][0][1]='sh.600000'
        with self.assertRaises(ValueError):normalize(self.raw,self.factors,self.identity)

    def test_invalid_status_rejected(self):
        self.raw['rows'][0][-1]='normal'
        with self.assertRaises(ValueError):normalize(self.raw,self.factors,self.identity)

    def test_empty_factors_not_assumed_one(self):
        self.factors['rows']=[]
        with self.assertRaises(ValueError):normalize(self.raw,self.factors,self.identity)

    def test_volume_unit_anomaly_preserved_and_invalid(self):
        self.raw['rows'][1][7]='100000'
        b=normalize(self.raw,self.factors,self.identity)
        self.assertFalse(b.source_row_valid.iloc[1]);self.assertEqual(len(b),3)

    def test_query_error_cannot_be_empty_success(self):
        class Query:
            error_code='10001001';error_msg='not logged in'
        with self.assertRaises(ValueError):checked_query(Query())

    def test_source_lock_rejects_concurrent_collector_and_releases(self):
        with tempfile.TemporaryDirectory() as directory:
            lock=Path(directory)/'source.lock'
            with source_lock(lock):
                with self.assertRaises(RuntimeError):
                    with source_lock(lock):self.fail('Concurrent source lock granted')
            with source_lock(lock):pass

    def test_only_connection_failure_triggers_source_circuit(self):
        self.assertTrue(connection_failure(dict(ok=False,attempts=[dict(error='Incomplete Baostock page')])))
        self.assertFalse(connection_failure(dict(ok=False,attempts=[dict(error='No dated adjustment basis')])))
        self.assertFalse(connection_failure(dict(ok=False,skipped=True)))

    def test_parallel_source_configuration_is_rejected(self):
        with patch('asr_universe_v8.load_spec',return_value=dict(data_workers=2)):
            with self.assertRaises(ValueError):collect()

    def test_price_cache_date_and_content_are_checked(self):
        with tempfile.TemporaryDirectory() as directory,patch('asr_universe_v8.DATA',Path(directory)):
            root=Path(directory);(root/'price_cache').mkdir()
            spec=load_spec();raw=root/'raw.gz'
            raw.write_bytes(gzip.compress(json.dumps(dict(symbol='sh600036',end=spec['cutoff'])).encode()))
            status=root/'price_cache/sh600036.json'
            value=dict(ok=True,start=spec['data_start'],end=spec['cutoff'],receipts=[],raw=dict(file='raw.gz',sha256=sha(raw)))
            status.write_text(json.dumps(value));self.assertIsNotNone(cached_price('sh600036'))
            value['end']='2000-01-01';status.write_text(json.dumps(value))
            with self.assertRaises(ValueError):cached_price('sh600036')
            value['end']=spec['cutoff'];status.write_text(json.dumps(value));raw.write_bytes(b'changed')
            with self.assertRaises(ValueError):cached_price('sh600036')

    def test_common_factor_catalog_does_not_backfill_future(self):
        b,cal=fixture()
        for c in ['open','high','low','close']:b['raw_'+c]=b[c]
        identity=dict(candidate_from=str(cal[0].date()),candidate_until_exclusive='')
        factors=[dict(d=str(cal[10].date()),f='2'),dict(d=str(cal[300].date()),f='3')]
        x=merge_factors(b,factors,identity)
        self.assertTrue(x.adjust_factor.iloc[:10].isna().all())
        factors[1]['f']='30';y=merge_factors(b,factors,identity)
        pd.testing.assert_frame_equal(x.iloc[:300],y.iloc[:300])

    def test_legacy_lots_do_not_fail_actual_amount_share_bounds(self):
        b,cal=fixture();b['volume_shares']=b.volume;b['volume']=b.volume/100
        original_volume=b.volume.copy()
        for c in ['open','high','low','close']:b['raw_'+c]=b[c]
        identity=dict(candidate_from=str(cal[0].date()),candidate_until_exclusive='')
        x=merge_factors(b,[dict(d='1900-01-01',f='1')],identity)
        self.assertTrue(x.source_row_valid.all())
        pd.testing.assert_series_equal(x.volume,original_volume)

    def test_empty_accounts_have_no_bootstrap_win_rate(self):
        _,cal=fixture();t=pd.DataFrame(columns=['entry_date','closed','net_return']);t['closed']=pd.Series(dtype=bool)
        result=paired_bootstrap(t,t,cal,repeats=10)
        self.assertIsNone(result['left_minus_right_win_rate']);self.assertIsNone(result['ci95'])


class TestFeatures(unittest.TestCase):
    def test_exact_original66_float32(self):
        b,cal=fixture();x,cols=feature_rows(b,'sh600036',cal,load_spec())
        expected=make_features(b).astype('float32');expected.index=b.date
        pd.testing.assert_frame_equal(x.set_index('date')[cols],expected.loc[x.date],check_names=False)
        self.assertEqual(len(cols),66)

    def test_physical_share_input_matches_legacy_lot_feature_input(self):
        b,cal=fixture();shares=np.random.default_rng(12).integers(10000000,50000000,len(b))
        b['volume_shares']=shares;b['volume']=shares/100
        x,cols=feature_rows(b,'sh600036',cal,load_spec())
        expected=make_features(b).astype('float32');expected.index=b.date
        pd.testing.assert_frame_equal(x.set_index('date')[cols],expected.loc[x.date],check_names=False)

    def test_future_perturbation_cannot_change_past_scores_input(self):
        b,cal=fixture();x,cols=feature_rows(b,'sh600036',cal,load_spec())
        altered=b.copy();altered.loc[300:,['open','high','low','close','amount']]*=5
        y,_=feature_rows(altered,'sh600036',cal,load_spec())
        pd.testing.assert_frame_equal(x.loc[x.date<cal[300],['date']+cols],y.loc[y.date<cal[300],['date']+cols])

    def test_future_label_missing_keeps_last_signal(self):
        b,cal=fixture();x,_=feature_rows(b,'sh600036',cal,load_spec())
        self.assertEqual(x.date.max(),cal[-1]);self.assertTrue(pd.isna(x.forward_ret.iloc[-1]))

    def test_unknown_st_and_suspension_not_scored(self):
        b,cal=fixture();b['is_st']=b.is_st.astype(object);b.loc[250:,'is_st']=None
        x,_=feature_rows(b,'sh600036',cal,load_spec());self.assertTrue(x.empty)
        b['is_st']=False;b['is_suspended']=True
        x,_=feature_rows(b,'sh600036',cal,load_spec());self.assertTrue(x.empty)

    def test_alias_backfill_cannot_create_age_or_change_features(self):
        b,cal=fixture(600);b.loc[:349,'candidate_interval']=False
        x,_=feature_rows(b,'sz001872',cal,load_spec());self.assertTrue(x.empty)

    def test_current_name_absent_from_eligibility(self):
        b,cal=fixture();b['current_name']='ST today only'
        x,_=feature_rows(b,'sh600036',cal,load_spec());self.assertGreater(len(x),0)

    def test_source_quality_excluded(self):
        b,cal=fixture();b['source_row_valid']=False
        x,_=feature_rows(b,'sh600036',cal,load_spec());self.assertTrue(x.empty)

    def test_deterministic_ties_and_original_subset(self):
        _,cal=fixture();p=pd.DataFrame(dict(date=[cal[0]]*3,symbol=['sh600003','sh600001','sh600002'],asr=[1.,1.,2.]))
        x=top_predictions(p,'asr',cal,{'sh600001','sh600002'})
        self.assertEqual(x.symbol.tolist(),['sh600002','sh600001'])

    def test_bootstrap_preserves_paired_equality(self):
        _,cal=fixture();t=pd.DataFrame(dict(entry_date=cal[::5],closed=True,net_return=np.tile([.1,-.1],36)))
        x=paired_bootstrap(t,t,cal,repeats=50)
        self.assertEqual(x['left_minus_right_win_rate'],0.);self.assertEqual(x['ci95'],[0.,0.])

    def test_cache_tampering_rejected_and_warm_cache_identical(self):
        b,cal=fixture()
        with tempfile.TemporaryDirectory() as directory, patch('asr_replay_v8.DATA',Path(directory)):
            root=Path(directory);source=root/'bars.parquet';b.to_parquet(source,index=False)
            record=dict(symbol='sh600036',bars=dict(file=source.name,sha256=sha(source)))
            args=(record,cal,load_spec());cold=feature_job(args);warm=feature_job(args)
            self.assertFalse(cold['cached']);self.assertTrue(warm['cached'])
            self.assertEqual(cold['sha256'],warm['sha256'])
            (root/cold['file']).write_bytes(b'changed')
            with self.assertRaises(ValueError):feature_job(args)

    def test_changed_source_cannot_reuse_cache(self):
        b,cal=fixture()
        with tempfile.TemporaryDirectory() as directory, patch('asr_replay_v8.DATA',Path(directory)):
            root=Path(directory);source=root/'bars.parquet';b.to_parquet(source,index=False)
            record=dict(symbol='sh600036',bars=dict(file=source.name,sha256=sha(source)))
            source.write_bytes(b'changed')
            with self.assertRaises(ValueError):feature_job((record,cal,load_spec()))

    def test_screen_rejects_swapped_collection_bars_and_missing_members(self):
        with tempfile.TemporaryDirectory() as directory,patch('asr_screen_v8.DATA',Path(directory)):
            root=Path(directory);source=root/'collection.json';source.write_text('{}')
            cache=root/'cache.parquet';cache.write_bytes(b'fixture')
            keys=dict(bars='registered-bars',spec=sha(SPEC),features=sha(ROOT/'feature_engine.py'),
                      pipeline=sha(ROOT/'asr_replay_v8.py'))
            record=dict(symbol='sh600036',file=cache.name,sha256=sha(cache),input_hashes=keys)
            collection=dict(requested=1,results=[dict(symbol='sh600036',ok=True,bars=dict(sha256='registered-bars'))])
            manifest=dict(spec_sha256=sha(SPEC),universe_requested=1,
                          collection_manifest_sha256=sha(source),results=[record])
            self.assertEqual(checked_feature_records(manifest,collection,source),[record])
            keys['bars']='different-bars'
            with self.assertRaises(ValueError):checked_feature_records(manifest,collection,source)
            keys['bars']='registered-bars';manifest['results']=[]
            with self.assertRaises(ValueError):checked_feature_records(manifest,collection,source)

    def test_csv_float32_scores_restore_original_precision_without_accepting_changed_scores(self):
        expected=pd.Series([.123456789,-.098765432],dtype='float32')
        saved=pd.read_csv(StringIO(expected.to_csv(index=False,header=['score']))).score
        assert_scores(saved,expected)
        with self.assertRaises(AssertionError):assert_scores(saved+.001,expected)
        perturbed=pd.Series(np.nextafter(expected.to_numpy(),np.float32(np.inf)))
        assert_scores(perturbed,expected,batch_prediction=True)
        with self.assertRaises(AssertionError):assert_scores(saved+.001,expected,batch_prediction=True)


if __name__=='__main__':unittest.main()
