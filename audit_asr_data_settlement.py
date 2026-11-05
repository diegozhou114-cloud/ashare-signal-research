"""Independent output, old-evidence, qualification and cash arithmetic audit."""
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha


def run():
    data=ROOT/'data_research/asr_v6'
    pub=ROOT/'reports_v3/asr_v6'
    qualification=json.loads((pub/'data_qualification.json').read_text())
    directory=data/'qualified'
    collection=json.loads((data/'collection_all.json').read_text())
    assert sha(ROOT/'research/archive/asr_v6_data_initial/asr_reference_ingest.py')==collection['source_sha256']
    for name,expected in qualification['output_sha256'].items():
        assert sha(directory/name)==expected,('qualified output changed',name)
    original=ROOT/'data_research/time_extension_v4'
    original_manifest=json.loads((original/'manifest.json').read_text())
    for name,expected in original_manifest['files'].items():
        assert sha(original/'bars'/name)==expected,('old raw data changed',name)
    v5=json.loads((ROOT/'reports_v3/asr_v5/summary.json').read_text())
    for name,expected in v5['source_sha256'].items():
        assert sha(ROOT/name)==expected,('old alpha/execution changed',name)
    for name,expected in v5['all_output_sha256'].items():
        assert sha(ROOT/'data_research/asr_v5/results'/name)==expected,('old predictions/results changed',name)
    baseline=ROOT/'data_research/time_extension_v4/results/lightgbm_full66_h5_scores.pkl'
    assert sha(baseline)==v5['baseline_source_sha256']
    bundle=ROOT/'models_v3/bundle.joblib'
    assert sha(bundle)==v5['frozen_production_model_sha256']
    rows=known=st=eligible=0
    conflicts=[]
    for summary in qualification['by_symbol']:
        f=pd.read_csv(directory/(summary['symbol']+'.csv.gz'),parse_dates=['date'])
        for c in ['is_st','is_suspended','has_original_bar','within_reported_listing_interval',
                  'status_name_conflict','negative_st_history_validated','eligible_reconstructed',
                  'strict_eligible','pit_eligible','price_conflict','identity_conflict']:
            f[c]=f[c].astype('boolean')
        assert not f.date.duplicated().any()
        assert not f.strict_eligible.any() and not f.pit_eligible.any()
        independent=(f.is_st.eq(False).fillna(False)&f.is_suspended.eq(False).fillna(False)&
            f.has_original_bar&f.within_reported_listing_interval&~f.status_name_conflict&f.negative_st_history_validated)
        assert f.eligible_reconstructed.eq(independent).all()
        assert f.loc[f.price_conflict|f.identity_conflict,'is_st'].isna().all()
        flagged=f[f.price_conflict|f.identity_conflict|f.status_name_conflict|f.volume_conflict]
        conflicts.extend(flagged[['date','symbol','price_conflict','identity_conflict',
                                'status_name_conflict','volume_conflict','is_st','is_suspended',
                                'has_original_bar','eligible_reconstructed']].to_dict(orient='records'))
        onbars=f[f.has_original_bar]
        assert len(onbars)==summary['original_bar_rows']
        assert int(onbars.is_st.notna().sum())==summary['st_known_on_bars']
        assert int(onbars.is_st.eq(True).sum())==summary['st_days_on_bars']
        if summary['original_cohort']:
            rows+=len(onbars);known+=int(onbars.is_st.notna().sum())
            st+=int(onbars.is_st.eq(True).sum());eligible+=int(onbars.eligible_reconstructed.sum())
    assert rows==sum(y['rows'] for y in qualification['by_year'])
    assert known==sum(y['st_known'] for y in qualification['by_year'])
    pd.DataFrame(conflicts).to_csv(pub/'data_conflicts.csv',index=False)
    scenario=json.loads((pub/'settlement_scenario.json').read_text())
    for case in scenario['scenarios']:
        last=case['final_snapshot'];D=Decimal
        cash=D(str(case['initial_cash_cny']))+sum((D(r['cash_delta']) for r in case['events']),D('0'))
        gross=D('1.972')*D(case['quantity']);tax=gross*D('.20')
        expected=D('200000')-D('33.85')*1000+D('34.00')*1000+gross-D(case['fees_cny'])
        assert cash==expected==D(last['cash'])
        assert gross==D(case['gross_dividend_cny']) and tax==D(last['dividend_tax_reserve'])
        assert expected-tax==D(last['nav_cny'])
        assert last['physical_shares']['sh600036']==0
        assert all(s['physical_shares']['sh600036']==1000 for s in case['snapshots'][:-1])
        assert not any(r['kind']=='tax_debit' for r in case['events'])
    result=dict(status='PASSED',auditor_sha256=sha(Path(__file__)),
         qualified_output_hashes_checked=len(qualification['output_sha256']),
         original_bar_files_unchanged=len(original_manifest['files']),
         original_alpha_execution_sources_unchanged=len(v5['source_sha256']),
         old_v5_output_hashes_unchanged=len(v5['all_output_sha256']),
         initial_collector_archived_and_hash_checked=True,conflict_rows_exported=len(conflicts),
         conflicts_sha256=sha(pub/'data_conflicts.csv'),
         baseline_prediction_unchanged=True,production_bundle_unchanged=True,
         production_bundle_sha256=sha(bundle),symbols_checked=len(qualification['by_symbol']),
         original_cohort_bar_rows=rows,original_cohort_st_known=known,original_cohort_st_unknown=rows-known,
         original_cohort_st_days=st,original_cohort_reconstructed_eligible=eligible,
         primary_backed_event_scenarios=len(scenario['scenarios']),
         full_pit_qualification=False,full_asr_replay=False,actual_brokerage_reconciliation=False,
         checks=['All original data/model/alpha/prediction/result fingerprints preserved',
                 'Unknown/ST/suspension/name-conflict rows never promoted to reconstructed eligibility',
                 'All strict/PIT entries remain false',
                 'Year and symbol counts independently reconciled',
                 'Cash-flow sum, physical shares, gross dividend, tax reserve and NAV independently reconciled'])
    dump(pub/'integrity_audit.json',result)
    print('ASR DATA/SETTLEMENT AUDIT PASSED',len(qualification['by_symbol']),'symbols')


if __name__=='__main__':run()
