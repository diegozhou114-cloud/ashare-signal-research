"""Synthetic prospective policy boundaries; no fixture is a live status proof."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_forward_collect_v124 as collector
import asr_four_model_forward_v124 as capture
import asr_four_model_gate_v124 as gate
import asr_forward_akshare_v80 as features
import asr_signal_audit_v124 as auditor
import asr_suspension_policy_v124 as policy
import asr_route_audit_v124 as routing


class SuspensionAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.spec = dict(day='2026-11-19', registered_at='2026-11-19T07:13:00+00:00', history_start='2025-01-01')
        self.sessions = ['2026-11-11', '2026-11-12', '2026-11-13', '2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19']
        self.symbols = ['sh600000', 'sh600185']
        self.url = 'https://static.cninfo.com.cn/finalpage/2026-11-19/fixture.PDF'
        self.row = dict(symbol='sh600185', announcement_id='fixture', published_date='2026-11-19',
            announcement_time_ms=1795017600000, title='Synthetic continuation', url=self.url)
        self.plan = dict(endpoint='https://www.cninfo.com.cn/new/hisAnnouncement/query', org_id='fixture',
            task=dict(symbol='sh600185', query_start='2026-11-19', query_end='2026-11-19'), data_directory='catalog')
        self.catalog = dict(symbol='sh600185', directory_complete=True, error=None, query_start='2026-11-19',
            query_end='2026-11-19', rows=[self.row])
        self.raw = dict(totalAnnouncement=1, announcements=[dict(secCode='600185', announcementId='fixture',
            announcementTime=self.row['announcement_time_ms'], announcementTitle=self.row['title'], adjunctUrl='finalpage/2026-11-19/fixture.PDF')])
        self.wire = dict(method='POST', url=self.plan['endpoint'], status=200,
            data=dict(stock='600185,fixture', seDate='2026-11-19~2026-11-19', pageNum=1), file='catalog/http/body.bin')
        self.receipt = dict(protocol_sha256='', directory_complete=True, source_stop=None, total=1, http_requests=1,
            collected_at='2026-11-19T07:11:00+00:00', output_sha256={})
        self.document = dict(collected_at='2026-11-19T02:30:00+00:00', results=[dict(announcement_id='fixture', ok=True,
            url=self.url, response=dict(http_status=200, file='primary.pdf', sha256=''))])
        self.fact = dict(symbol='sh600185', basis='SAME_DAY_AFFIRMATIVE_CONTINUATION', first_suspended_session='2026-11-12',
            through_session='2026-11-19', semantic_originals_reviewed=True, no_contradictory_status_notice=True,
            catalog_protocol='plan.json', catalog_collection='catalog_collection.json', reviewed_announcement_ids=['fixture'],
            anchor_announcement_id='fixture', primary_refs=[dict(collection='document_collection.json', source_file='primary.pdf',
                announcement_id='fixture', page=1, start=0, end=8, quote='continue')])
        self.review = dict(phase=policy.PHASE, day='2026-11-19', reviewed_at='2026-11-19T07:12:00+00:00',
            semantic_review_notes='SYNTHETIC policy fixture; not market eligibility.', historical_pit_certified=False,
            records=[self.fact], input_sha256={})

    def write(self, name, value):
        p = self.root / name; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
        return hashlib.sha256(p.read_bytes()).hexdigest()

    def save(self):
        paths = ['primary.pdf', 'plan.json', 'document_collection.json', 'catalog/catalog.json',
                 'catalog/http/body.bin', 'catalog/http/http000.json', 'catalog_collection.json']
        self.document['results'][0]['response']['sha256'] = self.write('primary.pdf', b'SYNTHETIC PDF; reader stubbed')
        self.receipt['protocol_sha256'] = self.write('plan.json', self.plan)
        self.write('document_collection.json', self.document); self.write('catalog/catalog.json', self.catalog)
        self.wire['sha256'] = self.write('catalog/http/body.bin', self.raw)
        self.write('catalog/http/http000.json', self.wire)
        self.receipt['output_sha256'] = {p:hashlib.sha256((self.root / p).read_bytes()).hexdigest()
            for p in ['catalog/catalog.json', 'catalog/http/body.bin', 'catalog/http/http000.json']}
        self.write('catalog_collection.json', self.receipt)
        self.review['input_sha256'] = {p:hashlib.sha256((self.root / p).read_bytes()).hexdigest() for p in paths}
        self.write('review.json', self.review)

    def required(self):
        self.save()
        def read(name): return json.loads((self.root / name).read_text())
        def checked(name, digest):
            p = self.root / name
            if hashlib.sha256(p.read_bytes()).hexdigest() != digest: raise ValueError('Changed fixture')
            return p
        class Page:
            def extract_text(self): return 'continue synthetic issuer text'
        class Reader:
            pages = [Page()]
            def __init__(self, path): pass
        with (patch.object(policy, 'ROOT', self.root), patch.object(policy, 'read', side_effect=read),
              patch.object(policy, 'checked', side_effect=checked), patch.object(policy, 'committed'), patch.object(policy, 'PdfReader', Reader)):
            return policy.required_sessions('review.json', self.spec, self.symbols, self.sessions)

    def test_reviewed_facts_require_exact_pre_suspension_session(self):
        self.assertEqual(self.required(), {'sh600185':['2026-11-11']})
        self.fact['basis'] = 'EXPLICIT_CLOSED_SESSION_INTERVAL'
        self.assertEqual(self.required(), {'sh600185':['2026-11-11']})

    def test_directory_must_be_postclose_fresh_and_before_registration(self):
        for clock in ['2026-11-19T02:25:00+00:00', '2026-11-18T07:11:00+00:00',
                      '2026-11-19T07:14:00+00:00', '2026-11-19T07:00:00+00:00']:
            self.receipt['collected_at'] = clock
            with self.subTest(clock=clock), self.assertRaises(ValueError): self.required()
        self.receipt['collected_at'] = '2026-11-19T07:11:00+00:00'
        self.spec['registered_at'] = '2026-11-19T07:25:00+00:00'
        with self.assertRaisesRegex(ValueError, 'Stale'): self.required()

    def test_future_review_and_later_originals_cannot_backdate_availability(self):
        self.review['reviewed_at'] = '2026-11-19T07:14:00+00:00'
        with self.assertRaises(ValueError): self.required()
        self.review['reviewed_at'] = '2026-11-19T07:12:00+00:00'
        self.document['collected_at'] = '2026-11-20T02:00:00+00:00'
        with self.assertRaises(ValueError): self.required()

    def test_unknown_end_and_prior_day_continuation_are_not_exemptions(self):
        for field, value in [('basis', 'PROVIDER_NULL_END'), ('through_session', None),
                             ('semantic_originals_reviewed', False), ('no_contradictory_status_notice', False)]:
            original = self.fact[field]; self.fact[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError): self.required()
            self.fact[field] = original
        self.row['published_date'] = '2026-11-18'
        self.row['announcement_time_ms'] = 1794931200000
        self.raw['announcements'][0]['announcementTime'] = 1794931200000
        self.plan['task']['query_start'] = self.catalog['query_start'] = '2026-11-18'
        self.wire['data']['seDate'] = '2026-11-18~2026-11-19'
        with self.assertRaises(ValueError): self.required()

    def test_partial_catalog_and_unreviewed_rows_are_rejected(self):
        for field, value in [('directory_complete', False), ('source_stop', 'BUDGET'), ('total', 2)]:
            original = self.receipt[field]; self.receipt[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError): self.required()
            self.receipt[field] = original
        self.fact['reviewed_announcement_ids'] = []
        with self.assertRaises(ValueError): self.required()

    def test_original_directory_identity_and_wire_date_cannot_be_substituted(self):
        self.raw['announcements'][0]['secCode'] = '600000'
        with self.assertRaises(ValueError): self.required()
        self.raw['announcements'][0]['secCode'] = '600185'
        self.wire['data']['seDate'] = '2026-11-18~2026-11-18'
        with self.assertRaises(ValueError): self.required()

    def test_primary_quote_and_anchor_url_are_verified_against_bytes(self):
        self.fact['primary_refs'][0]['quote'] = 'invented'
        with self.assertRaises(ValueError): self.required()
        self.fact['primary_refs'][0]['quote'] = 'continue'
        self.document['results'][0]['url'] = self.url.replace('fixture.PDF', 'wrong.PDF')
        with self.assertRaises(ValueError): self.required()

    def test_duplicate_outside_pool_and_noncovering_facts_fail_closed(self):
        for field, value in [('symbol', 'sh600999'), ('first_suspended_session', '2026-11-20'),
                             ('through_session', '2026-11-18')]:
            original = self.fact[field]; self.fact[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError): self.required()
            self.fact[field] = original
        self.review['records'] = [self.fact, deepcopy(self.fact)]
        with self.assertRaises(ValueError): self.required()

    def collect(self, failure=False, conflict=False):
        clients = []
        class Client:
            def __init__(self, directory, factor_profile=None, required_sessions=None, minimum_rows=None):
                self.router = type('Router', (), {})(); self.calls = []; clients.append(self)
            def fetch(client, symbol, start, end):
                client.calls.append((symbol, client.router.required_sessions))
                if failure: return dict(symbol=symbol, ok=False, reason='ALL_RAW_PROVIDERS_FAILED')
                dates = ['2026-11-11'] if symbol == 'sh600185' and not conflict else [end]
                file = self.root / (symbol + '.parquet'); pd.DataFrame(dict(date=dates)).to_parquet(file)
                return dict(symbol=symbol, ok=True, bars=str(file), bars_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        symbols = ['sh600000', 'sh600185', 'sh600001', 'sh600002']
        with patch.object(collector, 'ASRDataClient', Client):
            result = collector.collect_originals(symbols, {}, self.root, '2026-11-19', 28, required_by_symbol={'sh600185':['2026-11-11']})
        return symbols, clients, result

    def test_one_client_preserves_pool_and_restores_default_coverage_per_symbol(self):
        symbols, clients, (rows, used) = self.collect()
        self.assertEqual(len(clients), 1); self.assertEqual([r['symbol'] for r in rows], symbols)
        self.assertTrue(all(r['ok'] for r in rows)); self.assertEqual(used, 0)
        self.assertEqual(clients[0].calls, [(symbols[0], ('2026-11-19',)), (symbols[1], ('2026-11-11',)),
            (symbols[2], ('2026-11-19',)), (symbols[3], ('2026-11-19',))])

    def test_cache_outside_pool_and_invalid_prior_dates_cannot_relax_live_sources(self):
        for cache, required in [({'sh600185':{}}, {}), ({}, {'sh600999':['2026-11-11']}),
                                 ({}, {'sh600185':['2026-11-19']}), ({}, {'sh600185':[]})]:
            with self.subTest(cache=cache, required=required), self.assertRaises(ValueError):
                collector.collect_originals(self.symbols, cache, self.root, '2026-11-19', 14, required_by_symbol=required)

    def test_unknown_sources_remain_failures_in_the_original_denominator(self):
        symbols, _, (rows, _) = self.collect(failure=True)
        self.assertEqual([r['symbol'] for r in rows], symbols)
        self.assertFalse(any(r['ok'] for r in rows)); self.assertEqual(rows[-1]['reason'], 'NOT_ATTEMPTED_AFTER_THREE_FAILURES')

    def test_trading_during_claimed_suspension_blocks_capture_and_independent_audit(self):
        _, _, (rows, _) = self.collect(conflict=True)
        self.assertFalse(rows[1]['ok']); self.assertIn('CONFLICTS', rows[1]['reason'])
        bars = pd.DataFrame(dict(date=['2026-11-18']))
        with patch.object(auditor, 'original_live_source', return_value=(bars, None, 0)):
            with self.assertRaisesRegex(ValueError, 'contradict'):
                auditor.live_source(dict(symbol='sh600185'), dict(required_sessions_by_symbol={'sh600185':['2026-11-11']}), None, {}, {}, {}, None)

    def test_new_route_retains_deadline_backup_and_circuit_audit(self):
        import test_forward_failover_v120 as legacy
        with patch.object(legacy, 'audit', routing):
            legacy.ForwardFailoverTests('test_route_deadline_reaping_then_backup_and_circuit_are_independently_checked').test_route_deadline_reaping_then_backup_and_circuit_are_independently_checked()
        raw = pd.DataFrame(dict(date=['2026-11-11']))
        attempt = dict(accepted=True, coverage=dict(accepted=True, rows=1, minimum_rows=1,
            missing_required_sessions=[], absence_proves_suspension=False))
        self.assertTrue(routing.accepted_coverage(attempt, raw, ['2026-11-11'], 1))
        with self.assertRaises(ValueError): routing.accepted_coverage(attempt, raw, ['2026-11-19'], 1)

    def test_new_signal_audit_restores_source_binding_after_failure(self):
        before = (auditor.previous.REGISTRY, auditor.previous.routing, auditor.previous.live_source)
        def fail(protocol):
            self.assertEqual(auditor.previous.REGISTRY, capture.REGISTRY)
            self.assertIs(auditor.previous.routing, routing.routing)
            self.assertIs(auditor.previous.live_source, auditor.live_source)
            raise ValueError('Synthetic audit error')
        with patch.object(auditor, 'load_profile', return_value=({}, {})), patch.object(auditor.previous, 'verify', side_effect=fail), self.assertRaises(ValueError):
            auditor.verify('fixture')
        self.assertEqual((auditor.previous.REGISTRY, auditor.previous.routing, auditor.previous.live_source), before)

    def test_suspended_row_remains_an_exclusion_in_the_unchanged_feature_partition(self):
        rng = np.random.default_rng(4); records = []
        for symbol in self.symbols:
            dates = pd.bdate_range(end='2026-11-19', periods=300).strftime('%Y-%m-%d')
            if symbol == 'sh600185': dates = dates[dates <= '2026-11-11']
            n = len(dates); close = 10 * np.exp(rng.normal(0, .01, n).cumsum())
            bars = pd.DataFrame(dict(date=dates, open=close*.999, close=close, high=close*1.01,
                low=close*.99, volume=rng.integers(100000, 300000, n), amount=np.full(n, 50000000.)))
            file = self.root / (symbol + '_features.parquet'); bars.to_parquet(file, index=False)
            records.append(dict(symbol=symbol, bars=str(file), bars_sha256=hashlib.sha256(file.read_bytes()).hexdigest()))
        panel, exclusions = features.feature_matrix(records, [dict(symbol=s, name='Synthetic normal') for s in self.symbols], '2026-11-19')
        self.assertEqual(panel.symbol.tolist(), ['sh600000'])
        self.assertEqual(exclusions, [dict(symbol='sh600185', reason='NO_SIGNAL_DAY_BAR_NOT_ASSUMED_SUSPENDED')])
        self.assertEqual(len(panel) + len(exclusions), len(records))

    def test_prepare_cannot_reserve_an_intraday_cohort(self):
        class Clock:
            @staticmethod
            def now(zone): return datetime(2026, 11, 19, 2, tzinfo=timezone.utc)
        with patch.object(capture, 'datetime', Clock), patch.object(capture, 'registry', side_effect=AssertionError('Too early')), self.assertRaisesRegex(ValueError, 'after 15:10'):
            capture.prepare('2026-11-19', 'context', 'review', 0)

    def test_new_profile_binds_exact_review_and_per_symbol_override(self):
        rules = dict(registered_at='2026-11-19T02:00:00+00:00', frozen_sha256={'source.py':'hash'})
        spec = dict(self.spec, suspension_adapter=capture.REGISTRY, suspension_adapter_sha256='hash',
            suspension_review='review.json', required_sessions_by_symbol={'sh600185':['2026-11-11']},
            frozen_sha256={'source.py':'hash', 'review.json':'hash'})
        with (patch.object(capture, 'registry', return_value=rules), patch.object(capture.frozen, 'sha', return_value='hash'),
              patch.object(capture.frozen, 'current_context', return_value=([dict(symbol=s) for s in self.symbols], pd.DataFrame(dict(date=self.sessions)), {})),
              patch.object(capture, 'required_sessions', return_value={'sh600185':['2026-11-11']})):
            with patch.object(capture.previous, 'load_profile', return_value=(spec, {})):
                self.assertEqual(capture.load_profile('fixture')[0], spec)
            for field, value in [('suspension_adapter', 'old'), ('suspension_adapter_sha256', 'wrong'),
                                 ('required_sessions_by_symbol', {}), ('frozen_sha256', {'source.py':'hash'})]:
                changed = dict(spec, **{field:value})
                with self.subTest(field=field), patch.object(capture.previous, 'load_profile', return_value=(changed, {})), self.assertRaises(ValueError):
                    capture.load_profile('fixture')

    def test_run_restores_frozen_collector_and_keeps_frozen_scorer_on_error(self):
        original, scorer = capture.frozen.collect_originals, capture.frozen.score_four
        def fail(protocol):
            self.assertIs(capture.frozen.score_four, scorer)
            self.assertEqual(capture.frozen.collect_originals.keywords, {'required_by_symbol':{'sh600185':['2026-11-11']}})
            raise ValueError('Incomplete source capture')
        with patch.object(capture, 'load_profile', return_value=(dict(required_sessions_by_symbol={'sh600185':['2026-11-11']}), {})), patch.object(capture.frozen, 'run', side_effect=fail), self.assertRaises(ValueError):
            capture.run('fixture')
        self.assertIs(capture.frozen.collect_originals, original)

    def test_old_gate_dispatch_remains_unchanged(self):
        with patch.object(gate.previous.audit, 'read', return_value={}), patch.object(gate.previous, 'validated_audit', return_value={'old':'receipt'}) as validate:
            self.assertEqual(gate.validated_audit('old'), {'old':'receipt'})
            validate.assert_called_once_with('old')


if __name__ == '__main__': unittest.main(verbosity=2)
