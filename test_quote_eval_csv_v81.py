"""Real sealed-input score serialization parity, without labels or network."""
import unittest
from unittest.mock import patch

import asr_quote_eval_csv_v81 as compatible


class CSVScoreParityTests(unittest.TestCase):
    def test_real_three_model_sealed_rankings_and_original_precision(self):
        base=compatible.base
        profile=base.read('research/asr_v81_quote_eval.json')
        signal,rankings,symbols=compatible.signal_inputs(profile)
        self.assertEqual(len(symbols),2845)
        self.assertEqual(set(rankings),{'asr','ridge','asr_ranker_v58'})
        for name,frame in rankings.items():
            self.assertEqual(frame.score.dtype,base.np.dtype('float64'))
            self.assertEqual(set(frame.symbol),set(symbols))
            self.assertEqual(base.sha(base.ROOT/signal['rankings'][name]['file']),signal['rankings'][name]['sha256'])
        matrix=base.pd.read_parquet(base.ROOT/signal['common_input']['file'])
        self.assertEqual(len(matrix.select_dtypes(include=['float32']).columns),66)

    def test_changed_feature_order_is_still_rejected(self):
        base=compatible.base;load=base.joblib.load;calls=[]
        def changed(path):
            bundle=load(path);calls.append(path)
            if len(calls)==2:bundle['features']=list(reversed(bundle['features']))
            return bundle
        with patch.object(base.joblib,'load',side_effect=changed),self.assertRaisesRegex(ValueError,'feature lists'):
            compatible.signal_inputs(base.read('research/asr_v81_quote_eval.json'))

    def test_scoped_entrypoint_restores_original_helper_on_failure(self):
        original=compatible.base.signal_inputs
        with patch.object(compatible.base,'prepare',side_effect=ValueError('fixture failure')):
            with self.assertRaisesRegex(ValueError,'fixture failure'):compatible.call('prepare','fixture')
        self.assertIs(compatible.base.signal_inputs,original)


if __name__ == '__main__':
    unittest.main()
