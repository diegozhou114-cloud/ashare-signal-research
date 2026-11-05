"""Independent persisted selection, calendar, membership and ledger audit for v8."""
import json

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_universe_v8 import DATA, SPEC, load_spec
from audit_research_run import audit


def assert_scores(saved, expected, batch_prediction=False):
    # CSV writes float32 using its round-trip decimal representation. Restore that
    # original precision before comparing; float64 keeps the original tolerance.
    left,right=saved.to_numpy(dtype=expected.dtype),expected.to_numpy()
    tolerance=float(np.finfo(expected.dtype).eps) if batch_prediction else 1e-12
    assert np.allclose(left,right,rtol=tolerance,atol=tolerance)
    return dict(max_abs_score_error=float(np.max(np.abs(left-right))),tolerance=tolerance)


def run(source_complete_subset=False):
    pub=ROOT/'reports_v3/asr_v8';out=DATA/'results'
    if source_complete_subset:
        pub=pub/'source_complete_subset';out=DATA/'results_source_complete_subset'
    value=json.loads((pub/'summary.json').read_text());spec=load_spec()
    assert value['spec_sha256']==sha(SPEC)
    manifest_path=DATA/('subset_manifest.json' if source_complete_subset else 'manifest.json')
    assert value['manifest_sha256']==sha(manifest_path)
    assert value['model_retrained'] is False and value['qualification']['live_trading_approved'] is False
    assert value['qualification']['qualified_live_win_rate'] is None
    for name,digest in value['source_sha256'].items():assert sha(ROOT/name)==digest,name
    assert sha(ROOT/'models_v3/bundle.joblib')==value['frozen_model_sha256']
    old=ROOT/'data_research/time_extension_v4'
    prior=json.loads((old/'results/metadata.json').read_text())
    for fold in value['model_folds']:
        path=ROOT/fold['file'];assert sha(path)==fold['sha256']
        assert fold['sha256']==prior['all_output_sha256']['models/'+path.name]
        assert fold['last_train_label']<fold['test_start'] and fold['train_end']<fold['test_start']
    dates=pd.DatetimeIndex(pd.read_csv(old/'bars/sh000300.csv',parse_dates=['date']).date)
    dates=dates[(dates>=spec['evaluation_start'])&(dates<=spec['cutoff'])]
    signals=dates[::5]
    original=set(pd.read_csv(old/'frozen_universe.csv').symbol)-set(spec['excluded_quality'])
    intervals=pd.read_csv(ROOT/spec['identity_intervals'],dtype=str).fillna('').set_index('symbol')
    p=pd.read_parquet(out/'predictions.parquet')
    assert not p.duplicated(['date','symbol']).any()
    selected_rows=0;batch_rows=0;alias_exposures=[];entries=[]
    manifest=json.loads(manifest_path.read_text())
    bars={v['symbol']:v['bars'] for v in manifest['results'] if v['ok']}
    for cohort in ['original599','expanded']:
        for model in ['asr','ridge']:
            candidates=p[p.date.isin(signals)]
            if cohort=='original599':candidates=candidates[candidates.symbol.isin(original)]
            candidates=candidates[np.isfinite(candidates[model])]
            expected=candidates.sort_values(['date',model,'symbol'],ascending=[True,False,True]).groupby('date',sort=False).head(20)
            saved=pd.read_csv(out/(cohort+'__'+model+'__selection.csv'),parse_dates=['date'])
            assert list(zip(saved.date,saved.symbol))==list(zip(expected.date,expected.symbol))
            assert_scores(saved.score,expected[model])
            selected_rows+=len(saved)
            for symbol,g in saved.groupby('symbol'):
                identity=intervals.loc[symbol]
                assert g.date.ge(identity.candidate_from).all()
                if identity.candidate_until_exclusive:assert g.date.lt(identity.candidate_until_exclusive).all()
                record=bars[symbol];path=DATA/record['file'];assert sha(path)==record['sha256']
                b=pd.read_parquet(path).set_index('date').loc[g.date]
                assert b.is_st.eq(False).all() and b.is_suspended.eq(False).all()
                assert b.source_row_valid.all() and b.candidate_interval.all()
            for slip in [5,10,20]:
                stem=cohort+'__'+model+'__'+str(slip)+'bps'
                t=pd.read_csv(out/(stem+'__batches.csv'),parse_dates=['signal_date','entry_date','due_date','exit_date'])
                batch_rows+=len(t)
                entries.append(t[['symbol','entry_date']])
                for b in t.itertuples():
                    i=dates.get_loc(b.entry_date)
                    assert dates[i-1]==b.signal_date
                    if pd.notna(b.due_date):assert dates.get_loc(b.due_date)==i+5
                # Flag carried old aliases explicitly; synthetic v3 cannot transfer them as real shares.
                for old_code,new_code,boundary in [('sz000022','sz001872','2018-12-26'),('sz000043','sz001914','2019-12-16')]:
                    carried=t[t.symbol.eq(old_code)&t.entry_date.lt(boundary)&
                              (t.exit_date.isna()|t.exit_date.ge(boundary))]
                    if len(carried):alias_exposures.append(dict(run=stem,old_symbol=old_code,new_symbol=new_code,
                        boundary=boundary,carried_batches=len(carried)))
    unique_entries=pd.concat(entries).drop_duplicates()
    for symbol,g in unique_entries.groupby('symbol'):
        b=pd.read_parquet(DATA/bars[symbol]['file']).set_index('date').reindex(g.entry_date)
        assert b.is_st.eq(False).fillna(False).all() and b.is_suspended.eq(False).fillna(False).all()
        assert b.source_row_valid.fillna(False).all() and b.candidate_interval.fillna(False).all()
    screen_parity={}
    for model in ['asr','ridge']:
        screen_path=pub/('screen_'+model+'_'+str(dates[-1].date())+'.csv')
        screen_meta=json.loads(screen_path.with_suffix('.json').read_text())
        assert sha(screen_path)==screen_meta['sha256']
        expected=p[p.date.eq(dates[-1])].sort_values([model,'symbol'],ascending=[False,True])
        saved=pd.read_csv(screen_path)
        assert saved.symbol.tolist()==expected.symbol.tolist()
        # Different BLAS batch lengths may round float32 Ridge dot products
        # differently. Require agreement within dtype precision AND identical ranks.
        screen_parity[model]=assert_scores(saved.score,expected[model],batch_prediction=True)|dict(ranking_equal=True)
    result=dict(status='PASS_DIAGNOSTIC_AUDIT_NOT_QUALIFICATION',selected_rows=selected_rows,batch_rows=batch_rows,
        unique_stock_entry_dates_checked=len(unique_entries),screen_models_checked=2,
        screen_parity=screen_parity,
        historical_fold_files=len(value['model_folds']),alias_transition_exposures=alias_exposures,
        ledger=audit(out),source_sha256=sha(ROOT/'audit_asr_v8.py'),
        checks=['original fold hashes and label maturity','top20 rebuilt from all persisted scores without future labels',
                'same original/expanded calendar phase','actual signal and entry eligibility evidence',
                'exclusive code boundaries','T+1 and five-session maturity','old alias transition exposure disclosure',
                'every filled entry has explicit non-ST, non-suspended, valid in-boundary source row',
                'screen scores and full ranking match persisted historical predictions at original numeric precision'])
    dump(pub/'independent_audit.json',result)
    print(json.dumps(result,ensure_ascii=False))
    return result


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--source-complete-subset',action='store_true')
    run(p.parse_args().source_complete_subset)
