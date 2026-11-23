from copy import deepcopy
import json
from pathlib import Path
import unittest

from asr_full_day_pause_v99 import validate_binding
from asr_inherited_pauses_v96 import pause_on


class FullDayPauseTests(unittest.TestCase):
    def setUp(self):self.binding=json.loads(Path('research/asr_v99_full_day_binding.json').read_text())

    def test_affirmative_full_day_covers_only_that_open(self):
        fact=validate_binding(self.binding)
        self.assertIsNotNone(pause_on([fact],'sh600707','2013-03-29'))
        for day in ['2013-03-28','2013-04-01','2013-04-02']:
            self.assertIsNone(pause_on([fact],'sh600707',day))

    def test_changed_day_or_ST_date_or_erased_warning_is_refused(self):
        for k,v in [('full_session_date','2013-03-28'),('st_effective_date','2013-03-25'),('st_limit_fraction',.1),('risk_warning_removed',True)]:
            b=deepcopy(self.binding);b[k]=v
            with self.assertRaises(AssertionError):validate_binding(b)

    def test_forecast_or_other_document_cannot_replace_literal_full_day(self):
        b=deepcopy(self.binding);b['proofs'][0]['quote']='公司股票预计于2013年3月29日停牌一天'
        with self.assertRaises(AssertionError):validate_binding(b)
        b=deepcopy(self.binding);b['proofs'][0]['announcement_id']='62190410'
        with self.assertRaises(AssertionError):validate_binding(b)


if __name__=='__main__':unittest.main()
