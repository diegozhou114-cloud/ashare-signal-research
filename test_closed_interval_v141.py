"""Synthetic boundaries for current vendor corroboration; no live status proof."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import asr_suspension_policy_v141 as policy
import asr_four_model_forward_v141 as capture
import asr_four_model_gate_v141 as gate
import asr_signal_audit_v141 as auditor


class ClosedIntervalTests(unittest.TestCase):
    def setUp(self):
        self.spec = dict(day='2026-11-19', registered_at='2026-11-19T07:30:00+00:00')
        self.review = dict(reviewed_at='2026-11-19T07:29:00+00:00', input_sha256={
            'plan.json':'plan-hash', 'collection.json':'collection-hash',
            'source/receipt.json':'receipt-hash', 'source/request.json':'request-hash',
            'source/response.bin':'body-hash'})
        self.fact = dict(symbol='sz000635', basis=policy.BASIS, first_suspended_session='2026-11-13',
            through_session='2026-11-19', closed_vendor_interval=dict(protocol='plan.json', collection='collection.json'),
            primary_refs=[dict(quote='公司证券自 2026 年 11 月 13 日开市时起开始停牌。')])
        params = dict(sortColumns='SUSPEND_START_DATE', sortTypes='-1', pageSize='500', pageNumber='1',
            reportName='RPT_CUSTOM_SUSPEND_DATA_INTERFACE', columns='ALL', source='WEB', client='WEB',
            filter='(MARKET="全部")(DATETIME=\'2026-11-19\')')
        self.plan = dict(day='2026-11-19', registered_at='2026-11-19T07:24:00+00:00',
            url='https://datacenter-web.eastmoney.com/api/data/v1/get', params=params, data_directory='source')
        self.receipt = dict(ok=True, http_status=200, url=self.plan['url'], params=params,
            started_at='2026-11-19T07:25:00+00:00', finished_at='2026-11-19T07:25:01+00:00',
            retries=0, redirects_followed=0, file='source/response.bin', sha256='body-hash', rows=1)
        self.report = dict(protocol_sha256='plan-hash', worker=dict(returncode=0), maximum_http_requests=1,
            actual_http_requests=1, receipt=self.receipt, collected_at='2026-11-19T07:25:02+00:00')
        self.row = dict(SECURITY_CODE='000635', SECUCODE='000635.SZ', SUSPEND_START_DATE='2026-11-13 00:00:00',
            SUSPEND_START_TIME='2026-11-13 09:30:00', SUSPEND_END_TIME='2026-11-19 15:00:00',
            SUSPEND_EXPIRE='连续停牌', TRADE_MARKET='深交所主板', PREDICT_RESUME_DATE='2026-11-20 00:00:00')
        self.body = dict(success=True, result=dict(pages=1, count=1, data=[self.row]))
        self.request = {k:deepcopy(self.receipt[k]) for k in ('url','params','started_at','retries','redirects_followed')}

    def check(self):
        files = {'plan.json':self.plan, 'collection.json':self.report, 'source/response.bin':self.body,
                 'source/receipt.json':self.receipt, 'source/request.json':self.request}
        with patch.object(policy, 'read', side_effect=files.__getitem__), patch.object(policy, 'committed'):
            return policy.closed_interval(self.fact, self.review, self.spec)

    def test_exact_closed_interval_and_primary_start_pass(self):
        self.assertEqual(self.check(), self.row)

    def test_expected_resume_cannot_replace_missing_or_wrong_end(self):
        for end in (None, '', '2026-11-18 15:00:00', '2026-11-20 15:00:00', '2026-11-19 11:30:00'):
            with self.subTest(end=end):
                self.row['SUSPEND_END_TIME'] = end
                with self.assertRaisesRegex(ValueError, 'explicit closed'): self.check()

    def test_stale_intraday_future_and_wrong_order_clocks_rejected(self):
        for finish in ('2026-11-19T06:50:00+00:00', '2026-11-19T07:19:00+00:00', '2026-11-19T07:31:00+00:00'):
            self.receipt['finished_at'] = finish
            with self.subTest(finish=finish), self.assertRaises(ValueError): self.check()
        self.setUp(); self.review['reviewed_at'] = '2026-11-19T07:24:00+00:00'
        with self.assertRaisesRegex(ValueError, 'clock order'): self.check()

    def test_wrong_identity_exchange_start_or_through_day_rejected(self):
        for key, value in [('SECURITY_CODE','000001'), ('SECUCODE','000635.SH'),
                           ('TRADE_MARKET','深交所创业板'), ('SUSPEND_START_DATE','2026-11-12 00:00:00'),
                           ('SUSPEND_START_TIME','2026-11-13 10:00:00')]:
            self.setUp(); self.row[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError): self.check()
        self.setUp(); self.fact['through_session'] = '2026-11-20'
        with self.assertRaises(ValueError): self.check()

    def test_truncated_duplicate_wrong_day_request_and_failed_source_rejected(self):
        self.body['result']['pages'] = 2
        with self.assertRaisesRegex(ValueError, 'Incomplete'): self.check()
        self.setUp(); self.body['result']['data'].append(deepcopy(self.row)); self.body['result']['count'] = 2; self.receipt['rows'] = 2
        with self.assertRaisesRegex(ValueError, 'duplicated'): self.check()
        self.setUp(); self.plan['params']['filter'] = '(DATETIME=\'2026-11-18\')'
        with self.assertRaisesRegex(ValueError, 'exact-day'): self.check()
        self.setUp(); self.report['worker']['returncode'] = 1
        with self.assertRaisesRegex(ValueError, 'exact-day'): self.check()

    def test_missing_originals_wrong_payload_hash_and_modified_wire_request_rejected(self):
        for name in list(self.review['input_sha256']):
            self.setUp(); del self.review['input_sha256'][name]
            with self.subTest(name=name), self.assertRaises(ValueError): self.check()
        self.setUp(); self.receipt['sha256'] = 'other'
        with self.assertRaisesRegex(ValueError, 'receipt'): self.check()
        self.setUp(); self.request['params']['pageNumber'] = '2'
        with self.assertRaisesRegex(ValueError, 'original request'): self.check()

    def test_primary_start_quote_must_match_vendor_start(self):
        for quote in ('预计2026年11月13日停牌', '自2026年11月12日开市起开始停牌', '无此日期'):
            self.fact['primary_refs'] = [dict(quote=quote)]
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError, 'Primary original'): self.check()

    def test_primary_validator_and_additional_check_are_both_required_and_restored(self):
        original = policy.primary.BASES
        review = dict(self.review, records=[self.fact])
        def primary(*args):
            self.assertIn(policy.BASIS, policy.primary.BASES)
            return {'sz000635':['2026-11-12']}
        with (patch.object(policy, 'read', return_value=review),
              patch.object(policy.primary, 'required_sessions', side_effect=primary) as checked,
              patch.object(policy, 'closed_interval', side_effect=ValueError('vendor missing')) as extra):
            with self.assertRaisesRegex(ValueError, 'vendor missing'):
                policy.required_sessions('review.json', self.spec, ['sz000635'], [])
        checked.assert_called_once(); extra.assert_called_once()
        self.assertIs(policy.primary.BASES, original)


class AdapterBindingTests(unittest.TestCase):
    def test_bound_profile_uses_extended_policy_and_restores_primary_binding(self):
        original = capture.previous.required_sessions
        rules = dict(registered_at='2026-11-19T07:00:00+00:00', frozen_sha256={'source.py':'hash'})
        spec = dict(registered_at='2026-11-19T07:30:00+00:00', closed_interval_adapter=capture.REGISTRY,
            closed_interval_adapter_sha256='hash', frozen_sha256={'source.py':'hash'})
        def load(protocol):
            self.assertIs(capture.previous.required_sessions, policy.required_sessions)
            return spec, {'asr':'unchanged'}
        with (patch.object(capture,'registry',return_value=rules),
              patch.object(capture.frozen,'sha',return_value='hash'),
              patch.object(capture.previous,'load_profile',side_effect=load)):
            self.assertEqual(capture.load_profile('fixture'), (spec, {'asr':'unchanged'}))
        self.assertIs(capture.previous.required_sessions, original)

    def test_auditor_and_gate_dispatch_bind_new_registry_and_restore_after_error(self):
        before = (auditor.previous.REGISTRY, auditor.previous.load_profile)
        def fail_audit(protocol):
            self.assertEqual(auditor.previous.REGISTRY, capture.REGISTRY)
            self.assertIs(auditor.previous.load_profile, auditor.load_profile)
            raise ValueError('fixture audit failure')
        with (patch.object(auditor,'load_profile',return_value=({},{})),
              patch.object(auditor.previous,'verify',side_effect=fail_audit)):
            with self.assertRaisesRegex(ValueError,'fixture audit'): auditor.verify('fixture')
        self.assertEqual((auditor.previous.REGISTRY, auditor.previous.load_profile), before)
        before = (gate.previous.REGISTRY, gate.previous.load_profile)
        def fail_gate(protocol):
            self.assertEqual(gate.previous.REGISTRY, capture.REGISTRY)
            self.assertIs(gate.previous.load_profile, capture.load_profile)
            raise ValueError('fixture gate failure')
        with (patch.object(gate.previous.previous.audit,'read',return_value={'closed_interval_adapter':capture.REGISTRY}),
              patch.object(gate.previous,'validated_audit',side_effect=fail_gate)):
            with self.assertRaisesRegex(ValueError,'fixture gate'): gate.validated_audit('fixture')
        self.assertEqual((gate.previous.REGISTRY, gate.previous.load_profile), before)

    def test_unbound_adapter_rejected_and_old_policy_restored(self):
        original = capture.previous.required_sessions
        rules = dict(registered_at='2026-11-19T07:00:00+00:00', frozen_sha256={'source.py':'hash'})
        with patch.object(capture,'registry',return_value=rules), patch.object(capture.previous,'load_profile',return_value=({},{})):
            with self.assertRaisesRegex(ValueError,'Unbound'): capture.load_profile('fixture')
        self.assertIs(capture.previous.required_sessions, original)

    def test_run_restores_policy_on_capture_failure(self):
        original, scorer = capture.previous.required_sessions, capture.frozen.score_four
        def fail(protocol):
            self.assertIs(capture.previous.required_sessions, policy.required_sessions)
            self.assertIs(capture.frozen.score_four, scorer)
            raise ValueError('INCOMPLETE_SOURCE')
        with patch.object(capture,'load_profile',return_value=({},{})), patch.object(capture.previous,'run',side_effect=fail):
            with self.assertRaisesRegex(ValueError,'INCOMPLETE_SOURCE'): capture.run('fixture')
        self.assertIs(capture.previous.required_sessions,original)

    def test_legacy_gate_dispatch_remains_unchanged(self):
        with patch.object(gate.previous.previous.audit,'read',return_value={}), patch.object(gate.previous,'validated_audit',return_value={'old':'receipt'}) as legacy:
            self.assertEqual(gate.validated_audit('old'),{'old':'receipt'})
            legacy.assert_called_once_with('old')


if __name__ == '__main__': unittest.main(verbosity=2)
