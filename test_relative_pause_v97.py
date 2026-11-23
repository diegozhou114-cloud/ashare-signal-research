from copy import deepcopy
import json
from pathlib import Path
import unittest

from asr_inherited_pauses_v96 import pause_on
from asr_relative_pause_v97 import validate_binding


class RelativePauseTests(unittest.TestCase):
    def setUp(self):
        self.binding=json.loads(Path('research/asr_v97_relative_binding.json').read_text())

    def test_relative_date_only_explains_sessions_after_both_possible_days(self):
        fact=validate_binding(self.binding)
        for day in ['2013-01-24','2013-01-25','2013-02-01','2013-02-04']:
            self.assertIsNone(pause_on([fact],'sh600803',day))
        for day in ['2013-01-28','2013-01-29','2013-01-30','2013-01-31']:
            self.assertIsNotNone(pause_on([fact],'sh600803',day))

    def test_earlier_bound_or_later_resumption_or_certified_start_is_refused(self):
        for field,value in [('strict_lower_bound_date','2013-01-24'),('resumption_exclusive_date','2013-02-04'),('actual_start_date_certified',True)]:
            altered=deepcopy(self.binding);altered[field]=value
            with self.assertRaises(AssertionError):validate_binding(altered)

    def test_changed_literal_quote_or_linked_directory_is_refused(self):
        altered=deepcopy(self.binding);altered['proofs'][0]['quote']='公司股票从2013年1月25日开市起停牌'
        with self.assertRaises(AssertionError):validate_binding(altered)
        altered=deepcopy(self.binding);altered['catalog_day']='2013-01-24'
        with self.assertRaises(AssertionError):validate_binding(altered)


if __name__=='__main__':unittest.main()
