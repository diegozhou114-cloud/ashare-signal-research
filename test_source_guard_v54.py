"""Exercise the observed WAF failure through a fake network; no external requests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

import asr_source_guard_v54 as g


class GuardTests(unittest.TestCase):
    def test_observed_waf_response_prevents_all_later_same_host_requests(self):
        response=requests.Response();response.status_code=501
        response._content=b'<script>location.href="https://waf.tencent.com/501page.html";</script>'
        response.url='https://web.ifzq.gtimg.cn/path'
        with tempfile.TemporaryDirectory() as tmp,patch.object(g,'ROOT',Path(tmp)):
            client=g.GuardedHTTP(Path(tmp)/'http',minimum_interval=0)
            with patch.object(requests,'get',return_value=response) as network:
                for code in ['sh600000','sz000001','sz002385']:
                    with self.assertRaises(g.SourceBlocked):client.get(response.url,{'symbol':code})
                self.assertEqual(network.call_count,1)
                self.assertFalse(network.call_args.kwargs['allow_redirects'])
            self.assertEqual((Path(tmp)/'http/http0.bin').read_bytes(),response.content)
            self.assertIn('TENCENT_WAF_VALIDATION',(Path(tmp)/'http/http0.json').read_text())

    def test_preserved_block_is_applied_before_any_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            client=g.GuardedHTTP(Path(tmp),blocked_hosts=['web.ifzq.gtimg.cn'])
            with patch.object(requests,'get') as network:
                with self.assertRaises(g.SourceBlocked):client.get('https://web.ifzq.gtimg.cn/another')
                network.assert_not_called()

    def test_access_restriction_and_success_have_distinct_state(self):
        for code in [401,403,429]:
            self.assertIsNotNone(g.response_block_reason(code,b'limited'))
        self.assertIsNone(g.response_block_reason(200,b'{"data":[]}'))
        self.assertIsNone(g.response_block_reason(501,b'unsupported endpoint'))

    def test_successful_other_host_retains_response(self):
        response=requests.Response();response.status_code=200;response._content=b'current clock'
        response.url='https://qt.gtimg.cn/q=sh000300'
        with tempfile.TemporaryDirectory() as tmp,patch.object(g,'ROOT',Path(tmp)):
            client=g.GuardedHTTP(Path(tmp)/'http',blocked_hosts=['web.ifzq.gtimg.cn'],minimum_interval=0)
            with patch.object(requests,'get',return_value=response):
                self.assertIs(client.get(response.url),response)
            self.assertEqual(client.calls,1)
            self.assertNotIn('qt.gtimg.cn',client.blocked)

    def test_request_order_balances_exchanges_without_losing_remainder(self):
        rows=[{'symbol':s} for s in ['sz000002','sh600003','sz000001','sh600002','sh600001']]
        self.assertEqual(g.balanced_symbols(rows),['sh600001','sz000001','sh600002','sz000002','sh600003'])
        with self.assertRaises(ValueError):g.balanced_symbols([{'symbol':'sh600001'}]*2)
        with self.assertRaises(ValueError):g.balanced_symbols([{'symbol':'bj920001'}])


if __name__=='__main__':unittest.main()
