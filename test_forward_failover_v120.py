"""Prospective adapter binding, full-pool failure and nested route audit checks."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import asr_forward_collect_v120 as collector
import asr_four_model_forward_v120 as capture
import asr_four_model_gate_v120 as gate
import asr_route_audit_v120 as audit


class ForwardFailoverTests(unittest.TestCase):
    def test_new_client_is_single_batch_and_missing_source_preserves_full_denominator(self):
        clients = []
        class Client:
            def __init__(self,directory,factor_profile,required_sessions,minimum_rows):
                clients.append((directory,factor_profile,required_sessions,minimum_rows)); self.calls = []
            def fetch(self,symbol,start,end):
                self.calls.append(symbol)
                return dict(symbol=symbol,ok=False,reason='BOTH_SOURCES_UNAVAILABLE')
        symbols = ['sh600000','sh600001','sh600002','sh600003']
        with tempfile.TemporaryDirectory() as name,patch.object(collector,'ASRDataClient',Client):
            rows,used = collector.collect_originals(symbols,{},Path(name),'2026-11-19',28)
        self.assertEqual(len(clients),1); self.assertEqual(clients[0][2:],(['2026-11-19'],1))
        self.assertEqual([r['symbol'] for r in rows],symbols); self.assertEqual(used,0)
        self.assertEqual(rows[-1]['reason'],'NOT_ATTEMPTED_AFTER_THREE_FAILURES')
        self.assertFalse(any(r['ok'] for r in rows))

    def test_existing_sealed_cache_is_unchanged_in_observation_collector(self):
        with tempfile.TemporaryDirectory() as name:
            file = Path(name) / 'bars.parquet'
            pd.DataFrame(dict(date=['2026-11-19'],close=[1.0])).to_parquet(file,index=False)
            source = dict(symbol='sh600000',ok=True,bars=str(file),bars_sha256=capture.frozen.sha(file))
            with patch.object(collector,'ASRDataClient',side_effect=AssertionError('No live call')):
                rows,used = collector.collect_originals(['sh600000'],{'sh600000':source},Path(name),'2026-11-19',0)
            self.assertEqual(rows,[dict(source,source_mode='SAME_DATE_CAPTURE_CACHE')]); self.assertEqual(used,0)

    def test_route_coverage_rejects_missing_latest_day_and_tampered_acceptance(self):
        bars = pd.DataFrame(dict(date=['2026-11-17','2026-11-18']))
        attempt = dict(accepted=False,coverage=dict(accepted=False,rows=2,minimum_rows=1,
            missing_required_sessions=['2026-11-19'],absence_proves_suspension=False))
        self.assertFalse(audit.accepted_coverage(attempt,bars,['2026-11-19'],1))
        changed = deepcopy(attempt); changed['accepted'] = True
        with self.assertRaises(ValueError): audit.accepted_coverage(changed,bars,['2026-11-19'],1)
        changed = deepcopy(attempt); changed['coverage']['missing_required_sessions'] = []
        with self.assertRaises(ValueError): audit.accepted_coverage(changed,bars,['2026-11-19'],1)

    def test_route_deadline_reaping_then_backup_and_circuit_are_independently_checked(self):
        providers = audit.PROVIDERS
        with tempfile.TemporaryDirectory() as name:
            vendor = Path(name)
            for p in providers: (vendor / p).mkdir()
            spec = dict(history_start='2025-01-01',day='2026-11-19',registered_at='2026-11-19T07:11:00+00:00')
            worker_a = dict(provider=providers[0],symbol='sh600000',ok=False,category='UNAVAILABLE',error_type='HARD_DEADLINE',child_reaped=True)
            worker_b = dict(provider=providers[1],symbol='sh600000',ok=True,bars=str(vendor / 'b.parquet'),bars_sha256='fixture')
            bars = pd.DataFrame(dict(date=['2026-11-19']))
            route = dict(symbol='sh600000',start='2025-01-01',end='2026-11-19',required_sessions=['2026-11-19'],minimum_rows=1,
                absence_proves_suspension=False,ok=True,selected_provider=providers[1],unavailable_for_remainder_of_run={providers[0]:'HARD_DEADLINE'},
                attempts=[dict(provider=providers[0],worker=worker_a,accepted=False,provider_elapsed_seconds=12.01,fallback_dispatch_gap_seconds=None),
                    dict(provider=providers[1],worker=worker_b,accepted=True,provider_elapsed_seconds=.1,fallback_dispatch_gap_seconds=.0001,
                        coverage=dict(accepted=True,rows=1,minimum_rows=1,missing_required_sessions=[],absence_proves_suspension=False))])
            def read(file):
                p = Path(file)
                if p.name == 'worker_request.json':
                    return dict(directory=str(p.parent.resolve()),provider=p.parent.name,symbol='sh600000',start='2025-01-01',end='2026-11-19')
                if p.name == 'deadline.json': return worker_a
                raise AssertionError(p)
            # A successful real worker writes result.json. This test is a fully
            # labelled synthetic worker fixture, never actual network evidence.
            (vendor / providers[1] / 'result.json').write_text('{}')
            def read_results(file):
                return worker_b if Path(file).name == 'result.json' else read(file)
            def validate(r):
                with patch.object(audit,'add',side_effect=lambda evidence,p,*args:Path(p)),patch.object(audit,'read',side_effect=read_results),\
                     patch.object(audit,'http_rows',return_value=(['fixture'],1)),patch.object(audit,'raw_pair',return_value=(bars,None)),\
                     patch.object(audit.pd,'read_parquet',return_value=bars):
                    return audit.routing(r,spec,vendor,{}, {},dict.fromkeys(providers,0),datetime(2026,11,19,8,tzinfo=timezone.utc))
            selected,rows,calls = validate(route)
            self.assertEqual(selected,worker_b); self.assertEqual(calls,2)
            for mutation in ('unreaped','wrong_coverage','wrong_circuit','negative_dispatch'):
                changed = deepcopy(route)
                if mutation == 'unreaped': changed['attempts'][0]['worker']['child_reaped'] = False
                elif mutation == 'wrong_coverage': changed['attempts'][1]['coverage']['missing_required_sessions'] = ['2026-11-19']
                elif mutation == 'wrong_circuit': changed['unavailable_for_remainder_of_run'] = {}
                else: changed['attempts'][1]['fallback_dispatch_gap_seconds'] = -1
                with self.subTest(mutation=mutation),self.assertRaises(ValueError): validate(changed)

    def test_future_profile_requires_new_adapter_dates_and_full_input_binding(self):
        rules = dict(registered_at='2026-11-19T01:00:00+00:00',frozen_sha256={'source.py':'hash'})
        profile = dict(day='2026-11-19',registered_at='2026-11-19T07:11:00+00:00',capture_adapter=capture.REGISTRY,
            capture_adapter_sha256='hash',required_sessions=['2026-11-19'],source_minimum_rows=1,frozen_sha256={'source.py':'hash'})
        with patch.object(capture,'registry',return_value=rules),patch.object(capture.frozen,'sha',return_value='hash'):
            with patch.object(capture.frozen,'load_profile',return_value=(profile,{})): self.assertEqual(capture.load_profile('fixture')[0],profile)
            for field,value in [('capture_adapter','old'),('day','2026-11-18'),('required_sessions',['2026-11-18']),
                ('source_minimum_rows',251),('frozen_sha256',{}),('factor_profile','unregistered-cache')]:
                changed = dict(profile,**{field:value})
                with patch.object(capture.frozen,'load_profile',return_value=(changed,{})),self.subTest(field=field),self.assertRaises(ValueError): capture.load_profile('fixture')

    def test_run_uses_frozen_scoring_and_restores_collector_on_failure(self):
        original = capture.frozen.collect_originals; scorer = capture.frozen.score_four
        def fail(protocol):
            self.assertIs(capture.frozen.collect_originals,collector.collect_originals)
            self.assertIs(capture.frozen.score_four,scorer)
            raise ValueError('INCOMPLETE_CURRENT_SOURCE_NO_SIGNAL')
        with patch.object(capture,'load_profile',return_value=({},{})),patch.object(capture.frozen,'run',side_effect=fail),self.assertRaisesRegex(ValueError,'NO_SIGNAL'):
            capture.run('fixture')
        self.assertIs(capture.frozen.collect_originals,original)

    def test_prepare_rejects_intraday_before_reading_context(self):
        class Clock:
            @staticmethod
            def now(zone): return datetime(2026,11,19,2,tzinfo=timezone.utc)
        with (patch.object(capture,'datetime',Clock),
              patch.object(capture.frozen,'current_context',side_effect=AssertionError('No context/network before close')),
              self.assertRaisesRegex(ValueError,'after 15:10')):
            capture.prepare('2026-11-19','fixture',0)

    def test_legacy_gate_is_dispatched_without_rewriting_sealed_evidence(self):
        with patch.object(gate.frozen.audit,'read',return_value={}),patch.object(gate.frozen,'validated_audit',return_value={'old':'receipt'}) as checked:
            self.assertEqual(gate.validated_audit('old-contract'),{'old':'receipt'})
            checked.assert_called_once_with('old-contract')


if __name__ == '__main__': unittest.main(verbosity=2)
