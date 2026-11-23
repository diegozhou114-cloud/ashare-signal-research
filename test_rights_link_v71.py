"""Prevent wrong-period and missing-date corporate-action link promotion."""
import unittest

from asr_rights_link_v71 import fields,relation,walk


class RightsLinkTests(unittest.TestCase):
    def setUp(self):
        self.target=dict(symbol='sh600001',ex_date='2015-07-23',record_date='2015-07-22')

    def test_exact_event_dates(self):
        self.assertEqual(relation(self.target,dict(self.target)),'EXACT_EVENT_DATES_MATCH')

    def test_other_year_or_security_not_substituted(self):
        self.assertIsNone(relation(self.target,dict(self.target,ex_date='2016-07-23')))
        self.assertIsNone(relation(self.target,dict(self.target,symbol='sh600002')))

    def test_missing_target_record_date_retains_unknown(self):
        self.assertEqual(relation(dict(self.target,record_date=''),self.target),'EX_DATE_MATCH_TARGET_RECORD_UNKNOWN')

    def test_missing_or_conflicting_source_record_date(self):
        self.assertEqual(relation(self.target,dict(self.target,record_date='')),'EX_DATE_MATCH_SOURCE_RECORD_UNKNOWN')
        self.assertEqual(relation(self.target,dict(self.target,record_date='2015-07-21')),'RECORD_DATE_CONFLICT')

    def test_source_date_conflict_not_chosen_by_convenience(self):
        record=dict(self.target,fields=dict(ex_date={'value':'2015-07-24'}))
        self.assertEqual(relation(self.target,record),'SOURCE_EX_DATE_CONFLICT')

    def test_null_zero_and_absent_fields_are_distinct(self):
        self.assertEqual(fields({},['cash']),[])
        self.assertIsNone(fields({'fields':{'cash':{'value':None}}},['cash'])[0]['value'])
        self.assertEqual(fields({'cash':'0'},['cash'])[0]['value'],'0')

    def test_factor_observation_is_not_actual_ex_date(self):
        self.assertIsNone(relation(self.target,dict(symbol='sh600001',factor_observed_date='2015-07-23')))

    def test_json_pointer_and_nested_values_preserve_source(self):
        payload={'a/b~':[dict(self.target,event={'cash':'0.1'})]}
        pointer,record=next(walk(payload))
        self.assertEqual(pointer,'/a~1b~0/0')
        self.assertEqual(fields(record,['cash'])[0]['path'],'/event/cash')


if __name__=='__main__':
    unittest.main()
