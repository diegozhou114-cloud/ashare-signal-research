"""Exercise the SSE source policy with saved wire format and synthetic clocks."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import asr_sse_suspension_policy_v237 as policy
from research.collect_sse_stock_suspensions import URL, parameters, rows_from_response


class ExchangeSuspensionTests(unittest.TestCase):
    def setUp(self):
        self.task = dict(symbol='sh600185',start='2026-11-12',end='2026-11-20')
        self.wire = Path('data_research/asr_v236/exchange_status_precheck_20261120/sh600185.json').read_bytes()
        self.fact = dict(symbol='sh600185',first_suspended_session='2026-11-12',
            through_session='2026-11-20',exchange_status=dict(protocol='request.json',collection='report.json'),
            primary_refs=[dict(quote='自2026年11月12日（星期四）开市起开始停牌')])
        self.review = dict(reviewed_at='2026-11-20T07:11:00+00:00',
            input_sha256={'request.json':'A','report.json':'B','wire.json':'C'})
        self.spec = dict(day='2026-11-20',registered_at='2026-11-20T07:12:00+00:00')
        one = dict(symbol='sh600185',ok=True,http_status=200,url=URL,params=parameters(self.task),
            started_at='2026-11-20T07:10:03+00:00',finished_at='2026-11-20T07:10:04+00:00',
            server_date='Fri, 20 Nov 2026 07:10:03 GMT',source_file='wire.json',source_sha256='C',
            rows=rows_from_response(self.wire,self.task))
        self.registered = {
            'request.json':dict(after_close_day='2026-11-20',maximum_requests=1,tasks=[self.task],
                registered_at='2026-11-20T06:00:00+00:00'),
            'report.json':dict(protocol_sha256='A',maximum_requests=1,results=[one],
                observed_at='2026-11-20T07:10:05+00:00'),
        }

    def verify(self, registered=None):
        files = self.registered if registered is None else registered
        with (patch.object(policy.primary,'read',side_effect=files.__getitem__),
              patch.object(policy.primary,'committed'),
              patch.object(policy.primary,'checked') as raw):
            raw.return_value.read_bytes.return_value=self.wire
            return policy.verify_exchange(self.fact,self.review,self.spec)

    def test_accepts_current_ongoing_exchange_record(self):
        self.assertEqual(self.verify()['startStopDate'],'20261112')

    def test_rejects_before_close_stale_and_incomplete_evidence(self):
        for field, change in (
            ('started_at','2026-11-20T06:59:03+00:00'),
            ('server_date','Thu, 19 Nov 2026 07:10:03 GMT'),
            ('rows',[]),
        ):
            with self.subTest(field=field):
                bad=deepcopy(self.registered)
                bad['report.json']['results'][0][field]=change
                with self.assertRaises(ValueError):
                    self.verify(bad)

    def test_rejects_closed_record_and_wrong_security(self):
        saved=json.loads(self.wire)
        row=dict(saved['result'][0],endStopDate='20261119')
        saved['result']=saved['pageHelp']['data']=[row]
        self.wire=json.dumps(saved).encode()
        self.registered['report.json']['results'][0]['rows']=[row]
        with self.assertRaises(ValueError):
            self.verify()
        row['productCode']='600567'
        with self.assertRaises(ValueError):
            rows_from_response(json.dumps(saved),self.task)
