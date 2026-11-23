"""New dynamic context checks; archived and temporary data never enter real signals."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import copy
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
from contextlib import ExitStack

import pandas as pd

import asr_context_audit_v88 as context
import asr_forward_akshare_v80 as forward
from asr_quote_eval_v81 import calendar_extension

ROOT = context.ROOT
OLD = 'research/asr_v80_current_context.json'
PUBLIC = ROOT / 'reports_v3/asr_v80/current_context_20261117'
DATA = ROOT / 'data_research/asr_v80/current_context_20261117'
PROBE = ROOT / 'data_research/asr_v88/sina_benchmark_probe_20261118/http/01'


def save(root, name, value):
    file = root / name; file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(value, ensure_ascii=False)); return file


def fallback_fixture(root):
    directory = root / 'data/context'; public = root / 'reports/context'
    shutil.copytree(DATA, directory); public.mkdir(parents=True)
    summary = json.loads((PUBLIC / 'summary.json').read_text())
    jobs = {}
    for result in summary['results']:
        result = copy.deepcopy(result); job = result['job']
        for key in ('roster','risk','benchmark'):
            if key in result: result[key] = str(directory / job / Path(result[key]).name)
        save(root, str((directory / job / 'result.json').relative_to(root)), result)
        save(root, str((directory / job / 'request.json').relative_to(root)), dict(job=job,day='2026-11-17',directory=str(directory / job)))
        jobs[job] = result
    primary = dict(job='benchmark_eastmoney',ok=False,error_type='HARD_DEADLINE',child_reaped=True,
                   finished_at=jobs['benchmark_eastmoney']['finished_at'])
    save(root, 'data/context/benchmark_eastmoney/deadline.json', primary)
    worker = directory / 'benchmark_sina'; worker.mkdir()
    start = datetime.fromisoformat(primary['finished_at']) + timedelta(seconds=.01)
    request = dict(url='https://finance.sina.com.cn/realstock/company/sh000300/hisdata/klc_kl.js', method='get',
                   params={'d':'2020_2_4'},started_at=(start+timedelta(seconds=.01)).isoformat(),retries=0,redirects_followed=0)
    save(root, 'data/context/benchmark_sina/request.json', dict(job='benchmark_sina',day='2026-11-17',directory=str(worker)))
    save(root, 'data/context/benchmark_sina/http/01/request.json', request)
    shutil.copyfile(PROBE / 'response.bin', worker / 'http/01/response.bin')
    save(root, 'data/context/benchmark_sina/http/01/receipt.json', dict(request,ok=True,http_status=200,
        response_sha256=context.evidence.sha(worker / 'http/01/response.bin'),finished_at=(start+timedelta(seconds=.02)).isoformat()))
    benchmark = context.benchmark_from_bytes(request,(worker / 'http/01/response.bin').read_bytes(),'benchmark_sina','2026-11-17')
    benchmark.to_parquet(worker / 'benchmark.parquet',index=False)
    backup = dict(job='benchmark_sina',ok=True,started_at=start.isoformat(),finished_at=(start+timedelta(seconds=.03)).isoformat(),
        rows=len(benchmark),first=benchmark.date.iloc[0],last=benchmark.date.iloc[-1],benchmark=str(worker / 'benchmark.parquet'),
        benchmark_sha256=context.evidence.sha(worker / 'benchmark.parquet'),http_requests=1)
    save(root, 'data/context/benchmark_sina/result.json', backup)
    spec = json.loads((ROOT / OLD).read_text())
    spec.update(data_directory='data/context',report_directory='reports/context',frozen_sha256={})
    save(root, 'profile.json', spec)
    summary.update(results=[jobs['sse'],jobs['szse'],jobs['risk'],primary,backup,jobs['clocks']],
        spec_sha256=context.evidence.sha('profile.json'),registration_commit='HEAD',actual_http_requests=9,
        source_files_sha256={str(p.relative_to(directory)):context.evidence.sha(p) for p in directory.rglob('*') if p.is_file()})
    save(root, 'reports/context/summary.json', summary)
    return spec, summary


class ContextAuditTests(unittest.TestCase):
    def test_old_real_source_reconstruction_preserves_the_original_universe(self):
        _, summary, universe, benchmark, clocks, selected, calls = context.reconstruct(OLD)
        self.assertEqual(selected, 'benchmark_eastmoney'); self.assertEqual(calls, 8)
        self.assertEqual(universe, json.loads((PUBLIC / 'current_universe.json').read_text()))
        self.assertEqual(sum(r['reason'] is None for r in universe), 3052)
        pd.testing.assert_frame_equal(benchmark,pd.read_parquet(DATA / 'benchmark_eastmoney/benchmark.parquet'),check_exact=True)
        self.assertEqual(clocks,json.loads((PUBLIC / 'context_audit.json').read_text())['clocks'])

    def test_real_sina_probe_calendar_matches_the_original_benchmark_prefix(self):
        request=json.loads((PROBE / 'request.json').read_text()); body=(PROBE / 'response.bin').read_bytes()
        actual=context.benchmark_from_bytes(request,body,'benchmark_sina','2026-11-17')
        previous=pd.read_parquet(DATA / 'benchmark_eastmoney/benchmark.parquet')
        self.assertEqual(actual.date.tolist(),previous.date.tolist()); self.assertEqual(len(actual),453)
        calendar_extension(previous.date.tolist(),actual.date.tolist())
        with self.assertRaisesRegex(ValueError,'Stale/invalid'):
            context.benchmark_from_bytes(request,body,'benchmark_sina','2026-11-18')

    def test_wrong_sina_identity_executable_trailer_and_primary_window_rejected(self):
        request=json.loads((PROBE / 'request.json').read_text()); body=(PROBE / 'response.bin').read_bytes()
        with self.assertRaises(ValueError): context.benchmark_from_bytes(request,body.replace(b'KLC_KL_sh000300',b'KLC_KL_sh000001',1),'benchmark_sina','2026-11-17')
        with self.assertRaises(ValueError): context.benchmark_from_bytes(request,body+b';alert(1)','benchmark_sina','2026-11-17')
        first=DATA / 'benchmark_eastmoney/http/01'; wrong=json.loads((first / 'request.json').read_text())
        wrong['params']['end']='20261116'
        with self.assertRaises(ValueError): context.benchmark_from_bytes(wrong,(first / 'response.bin').read_bytes(),'benchmark_eastmoney','2026-11-17')

    def test_backup_only_after_failure_and_both_benchmarks_failure_rejected(self):
        results=json.loads((PUBLIC / 'summary.json').read_text())['results']
        self.assertEqual(context.selected_benchmark(results),'benchmark_eastmoney')
        changed=copy.deepcopy(results); changed.insert(-1,dict(job='benchmark_sina',ok=True))
        with self.assertRaises(ValueError): context.selected_benchmark(changed)
        changed[3]['ok']=False
        self.assertEqual(context.selected_benchmark(changed),'benchmark_sina')
        changed[4]['ok']=False
        with self.assertRaises(ValueError): context.selected_benchmark(changed)
        changed=copy.deepcopy(results); changed[1]['ok']=False
        with self.assertRaises(ValueError): context.selected_benchmark(changed)

    def test_risk_pages_must_be_complete_unique_and_have_constant_total(self):
        rows=[dict(request=json.loads(p.read_text()),body=p.with_name('response.bin').read_bytes())
            for p in sorted((DATA / 'risk/http').glob('*/request.json'))]
        self.assertEqual(len(context.risk_from_bytes(rows)),385)
        with self.assertRaises(ValueError): context.risk_from_bytes(rows[:-1])
        changed=copy.deepcopy(rows); payload=json.loads(changed[1]['body']); payload['data']['total']+=1
        changed[1]['body']=json.dumps(payload).encode()
        with self.assertRaises(ValueError): context.risk_from_bytes(changed)

    def test_benchmark_duplicate_missing_day_nonfinite_or_price_bounds_fail(self):
        frame=pd.DataFrame(dict(date=['2026-11-16','2026-11-17'],open=[10.,11.],close=[10.,11.],high=[10.,11.],low=[10.,11.],volume=[1,1]))
        for modified in [pd.concat([frame,frame.iloc[[-1]]]),frame.iloc[[0]],frame.assign(open=[10.,float('inf')]),frame.assign(high=[1.,1.])]:
            with self.assertRaises(ValueError): context.benchmark_frame(modified,'2026-11-17')

    def test_real_before_close_guard_precedes_preparation(self):
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026,11,18,3,tzinfo=timezone.utc)
        with patch.object(context,'datetime',Clock),patch.object(context,'registry') as registry:
            with self.assertRaises(ValueError): context.prepare('2026-11-18')
            registry.assert_not_called()

    def test_new_dated_contract_prepares_and_loads_without_network_or_reuse(self):
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026,11,18,8,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root=Path(temp).resolve()
            stack.enter_context(patch.object(context,'ROOT',root));stack.enter_context(patch.object(context.evidence,'ROOT',root))
            stack.enter_context(patch.object(context.evidence,'committed'));stack.enter_context(patch.object(context,'datetime',Clock))
            save(root,context.REGISTRY,dict(earliest_context_date='2026-11-18',registered_at='2026-11-18T02:00:00+00:00',frozen_sha256={}))
            protocol=context.prepare('2026-11-18');relative=str(protocol.relative_to(root))
            self.assertEqual(context.load(relative)['maximum_http_requests'],10)
            with self.assertRaises(ValueError):context.prepare('2026-11-18')
            changed=json.loads(protocol.read_text());changed['maximum_http_requests']=1;protocol.write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError,'dated context contract'):context.load(relative)

    def test_temporary_primary_deadline_backup_success_and_legacy_reader(self):
        # Actual archived bytes with synthetic local timing/routing, never adopted
        # as real November17 context. Tests fallback semantics in a new directory.
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root=Path(temp).resolve(); stack.enter_context(patch.object(context,'ROOT',root))
            stack.enter_context(patch.object(context.evidence,'ROOT',root))
            stack.enter_context(patch.object(context.evidence,'committed'))
            spec, summary=fallback_fixture(root)
            _,_,universe,benchmark,_,selected,calls=context.reconstruct('profile.json')
            self.assertEqual(selected,'benchmark_sina');self.assertEqual(calls,9)
            self.assertEqual(len(benchmark),453);self.assertEqual(sum(r['reason'] is None for r in universe),3052)
            save(root,context.REGISTRY,{})
            shutil.copyfile(ROOT / 'asr_context_audit_v88.py',root / 'asr_context_audit_v88.py')
            stack.enter_context(patch.object(context,'__file__',str(root / 'asr_context_audit_v88.py')))
            stack.enter_context(patch.object(context,'load',return_value=spec))
            result=context.verify('profile.json');audit=json.loads(result.read_text())
            self.assertTrue(audit['benchmark_fallback_used'])
            stack.enter_context(patch.object(forward,'ROOT',root));stack.enter_context(patch.object(forward,'committed'))
            eligible,observed,receipt=forward.current_context(dict(day='2026-11-17',context_protocol='profile.json'))
            self.assertEqual(len(eligible),3052);self.assertEqual(observed.date.tolist(),benchmark.date.tolist())
            self.assertEqual(receipt['benchmark_provider'],'benchmark_sina')
            with self.assertRaises(ValueError): context.verify('profile.json')

    def test_failed_selected_response_or_manifest_mutation_rejected(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(context.evidence,'ROOT',Path(temp).resolve()), patch.object(context.evidence,'committed'):
            root=Path(temp).resolve();_,summary=fallback_fixture(root)
            file=root / 'data/context/benchmark_sina/http/01/response.bin';file.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'evidence inventory'): context.reconstruct('profile.json')


if __name__ == '__main__': unittest.main()
