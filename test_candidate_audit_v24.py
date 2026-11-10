"""Adversarial checks of the independent audit, with no network or money replay."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import audit_asr_candidate_dates_v24 as audit


class DateAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review=audit.load('reports_v3/asr_v24/date_review.json')
        cls.base=audit.csv_rows('reports_v3/asr_v23/coverage.csv')
        cls.coverage=audit.csv_rows('reports_v3/asr_v24/coverage.csv')
        cls.targets=audit.csv_rows('research/asr_v24_candidate_targets.csv')
        cls.cases=audit.load('reports_v3/asr_v24/cases.json')
        cls.events={(e['symbol'],e['ex_date']):e for e in cls.review['events']}

    def check_coverage(self,coverage=None,cases=None,targets=None):
        return audit.verify_coverage(self.base,self.coverage if coverage is None else coverage,
            self.targets if targets is None else targets,self.cases if cases is None else cases,self.events)

    def test_real_population_and_clocks(self):
        self.assertEqual(self.check_coverage(),{'AFTER_ENTRY_DATE':103,'BEFORE_ENTRY_DATE':579,'SAME_DATE_CLOCK_UNKNOWN':88})

    def test_omitted_target_rejected(self):
        with self.assertRaises(AssertionError):self.check_coverage(targets=self.targets[:-1])

    def test_untouched_row_change_rejected(self):
        value=deepcopy(self.coverage);value[0]['record_date']='2013-04-24'
        with self.assertRaises(AssertionError):self.check_coverage(coverage=value)

    def test_same_day_clock_cannot_be_promoted(self):
        value=deepcopy(self.cases);c=next(c for c in value if c['publication_entry_relation']=='SAME_DATE_CLOCK_UNKNOWN')
        c['publication_entry_relation']='BEFORE_ENTRY_DATE'
        with self.assertRaises(AssertionError):self.check_coverage(cases=value)

    def test_pnl_injection_rejected(self):
        value=deepcopy(self.cases);value[0]['economic_pnl_cny']='1.00'
        with self.assertRaises(AssertionError):self.check_coverage(cases=value)

    def test_settlement_upgrade_rejected(self):
        value=deepcopy(self.cases);value[0]['books_posted']=True
        with self.assertRaises(AssertionError):self.check_coverage(cases=value)

    def test_single_digit_table_cells(self):
        self.assertEqual(audit.dates_in('Ａ股 2018/6/7 － 2018/6/8 2018/6/8'),['2018-06-07','2018-06-08','2018-06-08'])

    def test_split_date_and_invalid_date(self):
        self.assertEqual(audit.dates_in('除权除息日2016年7\n月18日'),['2016-07-18'])
        with self.assertRaises(ValueError):audit.dates_in('2025/2/30')

    def test_registered_split_page_number(self):
        card=self.review['events'][161];split=[q for q in card['quotes'] if q['kind'].startswith('manual_split')]
        self.assertEqual(audit.split_ex_date(card['source_id'],*[q['quote'] for q in split]),'2016-07-18')
        with self.assertRaises(AssertionError):audit.split_ex_date(card['source_id'],split[0]['quote'],'3\n月18日。')

    def test_issuer_and_date_mismatch_rejected(self):
        card=deepcopy(self.review['events'][0]);pages=['\n'.join(q['quote'] for q in card['quotes'])]
        audit.verify_card(card,pages)
        card['symbol']='sh600005'
        with self.assertRaises(AssertionError):audit.verify_card(card,pages)
        card=deepcopy(self.review['events'][0]);card['ex_date']='2021-08-16'
        with self.assertRaises(AssertionError):audit.verify_card(card,pages)

    def test_quote_wrong_page_rejected(self):
        card=deepcopy(self.review['events'][0]);pages=['\n'.join(q['quote'] for q in card['quotes']),'unrelated']
        card['quotes'][0]['page']=2
        with self.assertRaises(AssertionError):audit.verify_card(card,pages)

    def directory(self,change=None):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);event=dict(symbol='sz000001',query_start='2020-01-01',query_end='2020-01-31')
            item=dict(secCode='000001',announcementTime=1578499200000,announcementId='100',adjunctUrl='finalpage/x.PDF',announcementTitle='权益分派实施')
            payload=dict(pageNum='1',pageSize='30',column='szse',tabName='fulltext',plate='',stock='000001,org',
                searchkey='',secid='',category='',trade='',seDate='2020-01-01~2020-01-31',sortName='time',sortType='asc',isHLtitle='true')
            body=dict(totalAnnouncement=2,announcements=[item,deepcopy(item)])
            if change:change(body,payload)
            (root/'q.json').write_text(json.dumps(body));h=audit.digest(root/'q.json')
            receipts=[dict(page=1,file='q.json',sha256=h,total=body['totalAnnouncement'],raw_rows=len(body['announcements']))]
            http={'q.json':dict(ok=True,method='POST',url='https://www.cninfo.com.cn/new/hisAnnouncement/query',query=dict(data=payload))}
            with patch.object(audit,'ROOT',root):return audit.rebuild_directory(event,receipts,http,'org',dict(page_size=30,max_pages_per_query=20))

    def test_only_identical_alias_can_collapse(self):
        rows,aliases=self.directory();self.assertEqual((len(rows),len(aliases)),(1,1))
        def conflict(body,payload):body['announcements'][1]['announcementTitle']='changed'
        with self.assertRaises(AssertionError):self.directory(conflict)

    def test_wrong_request_and_missing_rows_rejected(self):
        def wrong(body,payload):payload['stock']='000002,org'
        with self.assertRaises(AssertionError):self.directory(wrong)
        def missing(body,payload):body['totalAnnouncement']=3
        with self.assertRaises(AssertionError):self.directory(missing)


if __name__=='__main__':unittest.main()
