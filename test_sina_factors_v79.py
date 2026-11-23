"""Training-convention and bounded factor collector regression tests."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha
from asr_sina_factors_v79 import canonical_bars, normalize_factor_response, run


class FactorTests(unittest.TestCase):
    def test_unrounded_factors_reproduce_three_frozen_training_price_histories(self):
        for symbol in ('sh600000','sz000001','sh603486'):
            original = pd.read_csv(ROOT / 'data_research/time_extension_v4/bars' / (symbol + '.csv'))
            original = original[original.date.ge('2025-01-01')].reset_index(drop=True)
            response = ROOT / 'data_research/asr_v79/akshare_router_20261117/akshare_sina' / symbol / 'akshare_sina/http/05/response.bin'
            factors = normalize_factor_response(response.read_text(), symbol)
            result = canonical_bars(original, factors, '2026-11-17')
            np.testing.assert_array_equal(result.adjust_factor, original.adjust_factor)
            np.testing.assert_allclose(result[['open','close','high','low']], original[['open','close','high','low']], rtol=1e-14, atol=1e-14)
            pd.testing.assert_frame_equal(result[['volume','amount']], original[['volume','amount']], check_exact=True)

    def test_future_factors_do_not_change_past_and_vendor_hfq_is_ignored(self):
        bars = pd.DataFrame(dict(date=['2026-11-16','2026-11-17'],volume=[10000,10000],amount=[10500000,10500000],
                                  raw_open=[10.,10.],raw_close=[11.,11.],raw_high=[12.,12.],raw_low=[9.,9.],
                                  open=[999.,999.],close=[999.,999.],high=[999.,999.],low=[999.,999.]))
        factors = pd.DataFrame(dict(date=['2025-01-01','2026-11-18'],factor=[2.,3.]))
        a = canonical_bars(bars,factors,'2026-11-17')
        factors.loc[1,'factor']=1000000
        b = canonical_bars(bars,factors,'2026-11-17')
        pd.testing.assert_frame_equal(a,b,check_exact=True)
        self.assertEqual(a.close.tolist(),[22.,22.])

    def test_missing_duplicate_or_invalid_factors_refuse_scoring_input(self):
        bars = pd.DataFrame(dict(date=['2026-11-16'],volume=[1],amount=[1000],raw_open=[10.],raw_close=[10.],raw_high=[10.],raw_low=[10.]))
        for factors in [pd.DataFrame(dict(date=['2026-11-17'],factor=[2.])),
                        pd.DataFrame(dict(date=['2025-01-01']*2,factor=[2.,3.])),
                        pd.DataFrame(dict(date=['2025-01-01'],factor=[0.])),
                        pd.DataFrame(dict(date=['2025-01-01'],factor=[float('nan')]))]:
            with self.subTest(factors=factors.to_dict()),self.assertRaises(ValueError):
                canonical_bars(bars,factors,'2026-11-17')

    def collector_spec(self, directory):
        summary=json.loads((ROOT/'research/asr_v79_sina_compat.json').read_text())
        sources={}
        for symbol in ('sh600000','sz000001','sh603486'):
            p=ROOT/'data_research/asr_v79/akshare_router_20261117/akshare_sina'/symbol/'akshare_sina/http/05/response.bin'
            sources[symbol]=dict(file=str(p),sha256=sha(p))
        p=ROOT/'data_research/asr_v79/sina_compat_new_pilot_20261117/sz002385/akshare_sina/http/05/response.bin'
        sources['sz002385']=dict(file=str(p),sha256=sha(p))
        return dict(frozen_sha256={},end='2026-11-17',universe=str(ROOT/'reports_v3/asr_v53/tencent_forward/2026-11-13/universe.json'),
                    maximum_new_requests=3048,workers=2,minimum_dispatch_gap_seconds=.5,
                    data_directory=str(directory/'data'),report_directory=str(directory/'report'),cached_factor_responses=sources)

    def check_stop(self, error, expected_calls):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);spec=self.collector_spec(path);file=path/'spec.json';file.write_text(json.dumps(spec))
            with patch('asr_sina_factors_v79.current_session'), \
                 patch('asr_sina_factors_v79.subprocess.check_output',side_effect=['fake\n',file.read_bytes()]), \
                 patch('asr_sina_factors_v79.collect_one',side_effect=lambda d,s:dict(symbol=s,ok=False,error_type=error)) as collect, \
                 contextlib.redirect_stdout(io.StringIO()):
                result=run(str(file))
            self.assertEqual(collect.call_count,expected_calls)
            self.assertFalse(result['source_complete'])
            self.assertIsNone(result['qualified_win_rate'])
            self.assertEqual(result['new_http_requests'],0)
            return result

    def test_access_block_latches_before_queued_worker_can_start(self):
        result=self.check_stop('AccessRestricted',1)
        self.assertEqual(result['halted_reason'],'ACCESS_RESTRICTION_STOP')

    def test_three_failures_stop_and_retain_unattempted(self):
        result=self.check_stop('ReadTimeout',3)
        self.assertEqual(result['halted_reason'],'THREE_CONSECUTIVE_COMPLETED_FAILURES')
        self.assertGreater(len(result['unattempted_symbols']),3000)


if __name__=='__main__':
    unittest.main()
