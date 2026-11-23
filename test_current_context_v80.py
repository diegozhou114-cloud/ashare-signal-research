"""Current-pool completeness, clocks, and bounded source-call checks."""
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import requests

from asr_current_context_v80 import ContextHTTP, LOCAL, normalize_benchmark, quote_clocks, risk_page, roster_rows


class CurrentContextTests(unittest.TestCase):
    def sz(self):
        return pd.DataFrame({'板块':['主板','主板','创业板'], 'A股代码':['000001','002001','300001'],
                             'A股简称':['平安银行','*ST示例','示例科技'], 'A股上市日期':['1991-04-03']*3})

    def test_exchange_board_and_current_risk_are_explicit(self):
        rows = roster_rows(self.sz(), 'szse', '2026-11-17')
        self.assertEqual([r['reason'] for r in rows], [None, 'RISK_OR_EXIT_NAME', 'EXCLUDED_BOARD'])
        self.assertEqual(rows[0]['symbol'], 'sz000001')

    def test_duplicate_unknown_or_conflicting_exchange_identity_rejected(self):
        for column, value in [('A股代码','000001'), ('A股上市日期',None), ('板块','未知板块')]:
            frame = self.sz()
            frame.loc[1,column] = value
            with self.subTest(column=column), self.assertRaises(ValueError):
                roster_rows(frame, 'szse', '2026-11-17')
        frame = self.sz(); frame.loc[2,'板块'] = '主板'
        with self.assertRaises(ValueError):
            roster_rows(frame, 'szse', '2026-11-17')

    def test_future_exchange_listing_rejected(self):
        frame = self.sz(); frame.loc[0,'A股上市日期'] = '2026-11-18'
        with self.assertRaises(ValueError):
            roster_rows(frame, 'szse', '2026-11-17')

    def test_risk_list_total_and_last_page_coverage(self):
        row = dict(f12='600001', f13=1, f14='*ST示例')
        payload = dict(rc=0, data=dict(total=3, diff=[row]))
        total, rows = risk_page(payload, 2, 2, 3)
        self.assertEqual(total,3); self.assertEqual(rows[0]['symbol'],'sh600001')
        for page, expected_total in [(1,3), (2,4)]:
            with self.subTest(page=page,expected_total=expected_total), self.assertRaises(ValueError):
                risk_page(payload,page,2,expected_total)

    def test_risk_identity_and_name_must_agree(self):
        for row in [dict(f12='600001',f13=1,f14='普通公司'),dict(f12='600001',f13=2,f14='ST示例')]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                risk_page(dict(rc=0,data=dict(total=1,diff=[row])),1,100)

    def clock_text(self, stamp='2026-11-17,15:00:00'):
        return '\n'.join('var hq_str_'+s+'="'+','.join(['示例']+['1']*29+[stamp])+'";' for s in ['sh000300','sz399001'])

    def test_both_index_clocks_required(self):
        now = datetime(2026,11,17,16,tzinfo=LOCAL)
        self.assertEqual(set(quote_clocks(self.clock_text(),'2026-11-17',now)), {'sh000300','sz399001'})
        with self.assertRaises(ValueError):
            quote_clocks(self.clock_text().splitlines()[0],'2026-11-17',now)

    def test_stale_intraday_and_future_clocks_rejected(self):
        now = datetime(2026,11,17,16,tzinfo=LOCAL)
        for stamp in ['2026-11-16,15:00:00','2026-11-17,14:59:59','2026-11-17,16:00:06']:
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                quote_clocks(self.clock_text(stamp),'2026-11-17',now)

    def test_benchmark_missing_latest_day_or_duplicate_calendar_rejected(self):
        frame = pd.DataFrame(dict(date=['2026-11-16','2026-11-17'],open=[10,10],close=[11,11],high=[12,12],low=[9,9]))
        self.assertEqual(len(normalize_benchmark(frame,'2026-11-17')),2)
        for bad in [frame.iloc[:1], pd.concat([frame,frame.iloc[[-1]]],ignore_index=True)]:
            with self.assertRaises(ValueError):
                normalize_benchmark(bad,'2026-11-17')

    def test_sdk_calls_have_limits_receipts_and_restore_patch(self):
        response = requests.Response(); response.status_code=200; response._content=b'{}'
        with tempfile.TemporaryDirectory() as temp, patch('requests.sessions.Session.request',return_value=response) as raw:
            original = requests.sessions.Session.request
            with ContextHTTP(Path(temp),'query.sse.com.cn',1):
                requests.get('https://query.sse.com.cn/example')
                self.assertEqual(raw.call_args.kwargs['timeout'],(3,5))
                self.assertFalse(raw.call_args.kwargs['allow_redirects'])
                with self.assertRaises(ValueError):
                    requests.get('https://query.sse.com.cn/example')
            self.assertIs(requests.sessions.Session.request,original)
            self.assertTrue((Path(temp)/'01/receipt.json').exists())
            self.assertEqual(raw.call_count,1)

    def test_unregistered_host_never_reaches_network(self):
        with tempfile.TemporaryDirectory() as temp, patch('requests.sessions.Session.request') as raw:
            with ContextHTTP(Path(temp),'query.sse.com.cn',1):
                with self.assertRaises(ValueError):
                    requests.get('https://unregistered.invalid/')
            raw.assert_not_called()


if __name__ == '__main__':
    unittest.main()
