"""Recover an audited closing context from complete jobs in same-day attempts."""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import asr_context_audit_v88 as audit
from asr_current_context_v80 import quote_clocks
from asr_eastmoney_pairs_v78 import write_json
from asr_signal_audit_v87 import clock, committed, path, read, require, sha


def recover(day, protocols, commit):
    jobs = {}
    receipts = {}
    now = datetime.now(timezone.utc)
    for protocol in protocols:
        spec = read(protocol)
        directory = path(spec['data_directory'])
        receipt_path = path(spec['report_directory']) / 'summary.json'
        if not receipt_path.is_file():
            continue
        summary = read(receipt_path)
        committed(protocol, summary['registration_commit'])
        require(spec['day'] == summary['day'] == day and summary['spec_sha256'] == sha(protocol),
                'Context attempt has the wrong date or protocol')
        for file, digest in spec['frozen_sha256'].items():
            require(sha(file) == digest, 'Changed source specification: ' + file)
        inventory = {str(file.relative_to(directory)): sha(file) for file in directory.rglob('*') if file.is_file()}
        require(inventory == summary['source_files_sha256'], 'Changed context attempt evidence')
        registered = clock(spec['registered_at'], day)
        finished = clock(summary['finished_at'], day, registered, now)
        for result in summary['results']:
            if result['ok']:
                rows, _ = audit.inspect_job(directory, result, day, registered, finished)
                jobs[result['job']] = (result, rows)
                receipts[result['job']] = dict(protocol=str(protocol), summary=str(receipt_path),
                                                summary_sha256=sha(receipt_path))

    required = ['sse', 'szse', 'risk', 'clocks']
    ready = all(job in jobs for job in required)
    benchmark_job = next((name for name in ('benchmark_eastmoney', 'benchmark_sina') if name in jobs), None)
    if not ready or not benchmark_job:
        return None

    listings = []
    for job in ('sse', 'szse'):
        result, (row,) = jobs[job]
        rebuilt = audit.roster_from_bytes(row['request'], row['body'], job, day)
        require(rebuilt == read(result['roster']) and sha(result['roster']) == result['roster_sha256'],
                'Changed exchange roster')
        listings.extend(rebuilt)
    require(len({row['symbol'] for row in listings}) == len(listings), 'Duplicate exchange identities')
    result, rows = jobs['risk']
    risk = audit.risk_from_bytes(rows)
    require(risk == read(result['risk']) and sha(result['risk']) == result['risk_sha256'], 'Changed risk directory')
    risk_symbols = {row['symbol'] for row in risk}
    universe = sorted((dict(row, provider_risk_member=row['symbol'] in risk_symbols) for row in listings),
                      key=lambda row: row['symbol'])
    require(all((row['reason'] == 'RISK_OR_EXIT_NAME') == row['provider_risk_member']
                for row in universe if row['board'] == '主板'), 'Exchange names and risk directory disagree')

    result, (row,) = jobs[benchmark_job]
    rebuilt = audit.benchmark_from_bytes(row['request'], row['body'], benchmark_job, day)
    require(sha(result['benchmark']) == result['benchmark_sha256'], 'Changed benchmark table')
    pd.testing.assert_frame_equal(pd.read_parquet(path(result['benchmark'])), rebuilt, check_exact=True)
    clocks, (row,) = jobs['clocks']
    require(row['request']['url'] == 'https://hq.sinajs.cn/list=sh000300,sz399001'
            and quote_clocks(row['body'].decode('gb18030'), day, clock(row['receipt']['finished_at'], day)) == clocks['clocks'],
            'Changed closing clocks')

    # Supply the existing consumer's context format with the original, checked job records.
    directory = path(f'reports_v3/asr_v88/current_context/{day}_combined')
    protocol = path(f'research/asr_daily_contracts/{day}/current_context_v88_combined.json')
    if protocol.exists():
        committed(protocol)
        return str(protocol.relative_to(audit.ROOT)), directory / 'context_audit.json'
    selected = [*required, benchmark_job]
    relative = str(protocol.relative_to(audit.ROOT))
    directory.mkdir()
    write_json(protocol, dict(day=day, report_directory=str(directory.relative_to(audit.ROOT)),
                              method='same_day_verified_jobs', sources={job: receipts[job] for job in selected},
                              auditor_sha256=sha(Path(__file__))))
    for source in {receipts[job]['summary'] for job in selected}:
        committed_source = path(source)
        if not committed_source.is_file():
            raise FileNotFoundError(committed_source)
    commit([protocol, *sorted({path(receipts[job]['summary']) for job in selected})],
           f'Register {day} combined same-day context evidence')
    summary_path, universe_path = directory / 'summary.json', directory / 'current_universe.json'
    write_json(summary_path, dict(day=day, spec_sha256=sha(protocol), results=[jobs[job][0] for job in selected]))
    write_json(universe_path, universe)
    result = directory / 'context_audit.json'
    write_json(result, dict(day=day, status='PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING',
                            summary_sha256=sha(summary_path), current_universe=str(universe_path),
                            current_universe_sha256=sha(universe_path), risk_disagreements=[],
                            benchmark_provider=benchmark_job, clocks=clocks['clocks'],
                            eligible_symbols=sum(row['reason'] is None for row in universe)))
    return relative, result
