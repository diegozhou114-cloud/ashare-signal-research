"""Time-boundary and missing-outcome checks for the expanded research runner."""
import unittest
import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from execution_v3 import _prepare
from audit_research_run import audit
from research_execution import simulate_batches
from run_time_market_gate import market_gate
import extend_research_history
from data_v3 import assemble
from run_expanded_research import (META, block_compare_length,
                                   closed_training_rows, temporal_folds)


class ExpandedResearchTests(unittest.TestCase):
    def test_fresh_history_collection_downloads_full_benchmark_clock(self):
        dates=pd.bdate_range('2010-01-04',periods=10)
        raw=pd.DataFrame(dict(day=dates,open=10.,high=11.,low=9.,close=10.,
                              volume=100000.,source='fixture_raw'))
        factors=[{'d':'1900-01-01','f':'1'}]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'research').mkdir();(root/'base/bars').mkdir(parents=True)
            spec={'data':{'base_snapshot':'base','expanded_snapshot':'extended',
                          'start':'2010-01-01','cutoff':'2010-01-15'}}
            (root/'research/time_extension_v4.json').write_text(json.dumps(spec))
            pd.DataFrame({'symbol':['sh600000']}).to_csv(root/'base/frozen_universe.csv',index=False)
            bars=assemble(raw,factors,spec['data']['cutoff'])
            for symbol in ['sh600000','sh000300']:
                bars.to_csv(root/'base/bars'/(symbol+'.csv'),index=False)
            with patch.object(extend_research_history,'ROOT',root), \
                 patch.object(extend_research_history,'history',return_value=raw) as fetch, \
                 patch.object(extend_research_history,'fetch_factors',return_value=factors):
                extend_research_history.run()
            fetch.assert_any_call('sh000300','2010-01-01','2010-01-15')
            restored=pd.read_csv(root/'extended/bars/sh000300.csv')
            self.assertEqual(len(restored),10)
            self.assertTrue(restored.adjust_factor.eq(1).all())
            manifest=json.loads((root/'extended/manifest.json').read_text())
            self.assertEqual(manifest['successful'],1)
            self.assertIn('sh000300.csv',manifest['files'])

    def test_market_gate_preserves_clock_and_uses_only_same_row_state(self):
        p=pd.DataFrame(dict(date=pd.bdate_range('2024-01-01',periods=3),
                            symbol='sh600000',score=[1.,2.,3.],benchmark_ma60=[.01,-.01,.02]))
        a=market_gate(p)
        self.assertEqual(len(a),3)
        self.assertTrue(pd.isna(a.score.iloc[1]))
        p.loc[2,'benchmark_ma60']=-.5
        z=market_gate(p)
        pd.testing.assert_frame_equal(a.iloc[:2],z.iloc[:2])

    def test_folds_preserve_unknown_test_labels_and_purge_mature_train(self):
        d=pd.bdate_range('2021-01-01','2024-12-31')
        p=pd.DataFrame(dict(date=d,liq_ok=True,target=.1,label_end=pd.Series(d).shift(-6)))
        p.loc[p.date>='2024-12-20','target']=np.nan
        spec=dict(start='2023-07-01',end='2024-12-31',gap_sessions=6,
                  training_sessions=504,minimum_eligible_train_dates=350)
        folds=list(temporal_folds(p,d,spec))
        self.assertEqual(len(folds),3)
        for a,tr,te,info in folds:
            self.assertLess(tr.label_end.max(),te.date.min())
            self.assertLess(tr.date.max(),d[d.get_loc(te.date.min())-6])
        self.assertTrue(folds[-1][2].target.isna().any())
        self.assertEqual(folds[-1][2].date.max(),d[-1])

    def test_meta_training_drops_late_exit_even_for_old_entry(self):
        d=pd.bdate_range('2023-01-02','2025-01-02')
        entries=d[(d>='2023-07-03')&(d<'2024-05-01')]
        t=pd.DataFrame(dict(entry_date=entries,signal_date=entries-pd.Timedelta(days=1),
                            symbol='sh600000',exit_date=entries+pd.Timedelta(days=7),
                            closed=True,pnl=np.where(np.arange(len(entries))%2,10.,-10.)))
        # A complete loss known only after fitting starts cannot train that model.
        t.loc[0,'exit_date']=pd.Timestamp('2024-08-01')
        f=pd.DataFrame(dict(date=t.signal_date,symbol=t.symbol))
        for c in META:f[c]=.1
        x=closed_training_rows(t,f,'2023-07-01','2024-06-30',pd.Timestamp('2024-07-01'),d)
        self.assertEqual(len(x),len(t)-1)
        self.assertLess(x.exit_date.max(),pd.Timestamp('2024-07-01'))

    def test_empty_selection_keeps_schema_cash_and_undefined_win_rate(self):
        d=pd.bdate_range('2024-01-01',periods=30)
        b=pd.DataFrame(dict(date=d,open=10.,close=10.,raw_open=10.,raw_close=10.,
                             adjust_factor=1.,amount=1e8))
        p=pd.DataFrame(dict(date=d,symbol='sh600000',score=np.nan))
        m,e,o,t=simulate_batches(p,_prepare({'sh600000':b},['sh600000']),d,5,mode='diagnostic')
        self.assertEqual(m['cumulative_return'],0.)
        self.assertIsNone(m['win_rate'])
        self.assertTrue({'entry_date','exit_date','pnl','closed'}.issubset(t))
        self.assertTrue({'notional','commission','stamp_tax'}.issubset(o))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder);hashes={}
            for suffix,frame in [('equity',e),('orders',o),('batches',t)]:
                file=path/('cash_only__'+suffix+'.csv');frame.to_csv(file,index=False)
                hashes[file.name]=hashlib.sha256(file.read_bytes()).hexdigest()
            (path/'metadata.json').write_text(json.dumps({'all_output_sha256':hashes}))
            self.assertEqual(audit(path)['status'],'PASS')

    def test_alternative_block_lengths_use_paired_dates(self):
        d=pd.bdate_range('2024-01-01',periods=60)
        t=pd.DataFrame(dict(entry_date=d,closed=True,net_return=np.where(np.arange(60)%2,.01,-.01)))
        for length in [10,40]:
            ci=block_compare_length(t,t,d,length)
            self.assertEqual(ci['win_rate_delta_95pct'],[0.,0.])
            self.assertEqual(ci['mean_net_return_delta_95pct'],[0.,0.])


if __name__=='__main__':unittest.main()
