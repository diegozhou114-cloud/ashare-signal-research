"""Offline collection guards; no real network or shared research-cache writes."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import asr_collect_candidates_v24 as batch


class CandidateCollection(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.spec=deepcopy(json.loads(batch.SPEC.read_text()))
        self.patches=[patch.object(batch,'ROOT',self.root),patch.object(batch,'DATA',self.root/'data_research/asr_v24'),
            patch.object(batch,'PUB',self.root/'reports_v3/asr_v24')]
        for p in self.patches:p.start()

    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()

    def response(self,status=200,body=b'{}'):
        return type('Response',(),dict(status_code=status,content=body,url='https://example.test/response'))()

    def event(self):
        return dict(symbol='sh600004',ex_date='2021-08-13',query_start='2021-06-14',query_end='2021-08-23')

    def row(self,i,**fields):
        r=dict(secCode='600004',announcementTime=int(datetime(2021,8,7,tzinfo=timezone.utc).timestamp()*1000),
            announcementTitle='2020年年度权益分派实施公告',announcementId=str(i),adjunctUrl='finalpage/2021-08-07/'+str(i)+'.PDF')
        return dict(r,**fields)

    def test_attempt_budget_persists_across_restart(self):
        c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request',return_value=self.response(503)) as net:
            with self.assertRaises(ValueError):c.request('probe','GET','https://example.test/query')
            c=batch.Collector(self.spec)
            with self.assertRaises(ValueError):c.request('probe','GET','https://example.test/query')
        self.assertEqual(net.call_count,2);self.assertEqual(len(c.receipts),2)

    def test_successful_identical_request_uses_validated_cache(self):
        c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request',return_value=self.response()) as net:
            first=c.request('query','POST','https://example.test/query',data={'stock':'600004,org'})
            second=batch.Collector(self.spec).request('same','POST','https://example.test/query',data={'stock':'600004,org'})
        self.assertEqual(first,second);self.assertEqual(net.call_count,1)

    def test_query_identity_changes_do_not_reuse_old_response(self):
        c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request',return_value=self.response()) as net:
            c.request('a','POST','https://example.test/query',data={'stock':'600004,org'})
            c.request('b','POST','https://example.test/query',data={'stock':'600008,org2'})
        self.assertEqual(net.call_count,2)

    def test_cache_mutation_fails_before_network(self):
        c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request',return_value=self.response()):p=c.request('a','GET','https://example.test/query')
        p.write_bytes(b'changed')
        with patch.object(batch.SESSION,'request') as net,self.assertRaises(ValueError):
            c.request('b','GET','https://example.test/query')
        net.assert_not_called()

    def test_request_budget_stops_before_network(self):
        self.spec['collection']['maximum_requests']=0;c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request') as net,self.assertRaises(ValueError):c.request('a','GET','https://example.test/query')
        net.assert_not_called()

    def test_pdf_budget_stops_before_new_download(self):
        self.spec['collection']['max_documents']=0;c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request') as net,self.assertRaises(ValueError):c.request('a','GET','https://example.test/a.PDF')
        net.assert_not_called()

    def test_http200_html_is_not_a_pdf(self):
        c=batch.Collector(self.spec)
        with patch.object(batch.SESSION,'request',return_value=self.response(body=b'<html>captcha</html>')),self.assertRaises(ValueError):
            c.document(dict(announcement_id='1',url='https://example.test/a.PDF'))
        self.assertEqual(len(c.receipts),1)

    def test_wrong_issuer_directory_is_rejected(self):
        c=batch.Collector(self.spec);value={'totalAnnouncement':1,'announcements':[self.row(1,secCode='600008')]}
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())),self.assertRaises(ValueError):
            c.announcements(self.event(),'org')

    def test_incomplete_pagination_is_rejected(self):
        self.spec['collection'].update(page_size=2,max_pages_per_query=1);c=batch.Collector(self.spec)
        value={'totalAnnouncement':3,'announcements':[self.row(1),self.row(2)]}
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())),self.assertRaises(ValueError):
            c.announcements(self.event(),'org')

    def test_complete_pagination_preserves_all_rows(self):
        self.spec['collection']['page_size']=2;c=batch.Collector(self.spec)
        values=[dict(totalAnnouncement=3,announcements=[self.row(1),self.row(2)]),dict(totalAnnouncement=3,announcements=[self.row(3)])]
        with patch.object(batch.SESSION,'request',side_effect=[self.response(body=json.dumps(v).encode()) for v in values]):
            rows,receipts=c.announcements(self.event(),'org')
        self.assertEqual([r['announcement_id'] for r in rows],['1','2','3']);self.assertEqual(len(receipts),2)

    def test_duplicate_directory_rows_are_rejected(self):
        c=batch.Collector(self.spec);value={'totalAnnouncement':2,'announcements':[self.row(1),self.row(1)]}
        with patch.object(batch.SESSION,'request',return_value=self.response(body=json.dumps(value).encode())),self.assertRaises(ValueError):
            c.announcements(self.event(),'org')

    def test_title_filter_keeps_correction_and_cancellation(self):
        budget=self.spec['collection']
        self.assertTrue(batch.relevant('关于取消年度权益分派的公告',budget))
        self.assertTrue(batch.relevant('2015年利润分配实施更正公告',budget))
        self.assertFalse(batch.relevant('关于实施员工持股计划的公告',budget))


if __name__ == '__main__':unittest.main()
