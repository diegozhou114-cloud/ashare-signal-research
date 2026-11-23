"""Source parsing/unit checks using synthetic and already captured pilot responses."""
import json
import unittest

import numpy as np

from asr_forward_v53 import ROOT,normalize_pair
from asr_forward_tencent_v53 import parse_bars


class TencentTests(unittest.TestCase):
    def test_source_amount_units_and_hands_without_price_proxy(self):
        raw={'data':{'sz000001':{'day':[['2026-11-13','10','11','12','9','123',{},'1.2','98.76']]}}}
        frame=parse_bars('prefix='+json.dumps(raw),'sz000001','raw','2026-11-13')
        self.assertEqual(frame['成交额'].iloc[0],987600.)
        self.assertEqual(frame['成交量'].iloc[0],123.)

    def test_missing_actual_amount_and_future_bar_rejected(self):
        for row in [['2026-11-13','10','11','12','9','123'],['2026-11-16','10','11','12','9','123',{},'1','10']]:
            with self.assertRaises(ValueError):
                parse_bars(json.dumps({'data':{'sz000001':{'day':[row]}}}),'sz000001','raw','2026-11-13')

    def test_preserved_two_pilots_pair_align_and_have_current_amount(self):
        for symbol in ['sz000001','sh600000']:
            raw=parse_bars((ROOT/f'data_research/asr_v53/extended_schema_probe/{symbol}_raw.bin').read_text(),symbol,'raw','2026-11-13')
            hfq=parse_bars((ROOT/f'data_research/asr_v53/repair_probe/{symbol}_tencent_hfq.bin').read_text(),symbol,'hfq','2026-11-13')
            b=normalize_pair(raw,hfq,'2026-11-13')
            self.assertEqual(len(b),451)
            self.assertEqual(b.date.iloc[-1],'2026-11-13')
            self.assertTrue((b.amount>0).all())
            np.testing.assert_array_equal(b.volume,raw['成交量'])


if __name__=='__main__':unittest.main()
