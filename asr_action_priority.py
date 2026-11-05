"""Baseline holding-exposure registry and bounded primary-disclosure discovery."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pandas as pd

from asr_primary_fetch import fetch
from asr_reference_ingest import ROOT, dump, sha

BASELINES = {
    'asr': 'data_research/asr_v5/results/asr_current66__5bps__batches.csv',
    'ridge': 'data_research/time_extension_v4/results/linear_full66_h5__5bps__batches.csv',
}


def exposures(gaps, batches, strategy):
    merged = gaps.merge(batches[['symbol', 'entry_date', 'exit_date', 'batch_id']], on='symbol')
    date = pd.to_datetime(merged.factor_observed_date)
    # Entry at ex-date open has no record-close entitlement. Exit on ex-date does.
    selected = (pd.to_datetime(merged.entry_date).lt(date) &
                pd.to_datetime(merged.exit_date.fillna('2026-10-23')).ge(date))
    result = merged[selected].copy();result['strategy'] = strategy
    return result


def registry():
    gap_path = ROOT/'data_research/asr_v6/qualified/factor_event_gaps.csv'
    qualification = json.loads((ROOT/'reports_v3/asr_v6/data_qualification.json').read_text())
    if sha(gap_path) != qualification['output_sha256'][gap_path.name]: raise ValueError('Changed event gaps')
    v5 = json.loads((ROOT/'reports_v3/asr_v5/summary.json').read_text())
    v4 = json.loads((ROOT/'data_research/time_extension_v4/results/metadata.json').read_text())
    frames = []
    for strategy, relative in BASELINES.items():
        path = ROOT/relative
        expected = (v5 if strategy == 'asr' else v4)['all_output_sha256'][path.name]
        if sha(path) != expected: raise ValueError('Changed baseline batches')
        frames.append(exposures(pd.read_csv(gap_path), pd.read_csv(path), strategy))
    all_exposures = pd.concat(frames, ignore_index=True)
    unique = all_exposures.drop_duplicates(['symbol', 'factor_observed_date']).copy()
    unique['priority'] = unique.issues.map(
        lambda value:0 if 'cash_only_factor_ratio_disagreement' in value.split('|') else 1)
    unique = unique.sort_values(['priority', 'factor_observed_date', 'symbol'])
    out = ROOT/'data_research/asr_v7/actions';out.mkdir(parents=True, exist_ok=True)
    all_exposures.to_csv(out/'holding_factor_exposures.csv', index=False)
    unique.to_csv(out/'unique_holding_events.csv', index=False)
    pub = ROOT/'reports_v3/asr_v7';pub.mkdir(parents=True, exist_ok=True)
    unique[unique.priority.eq(0)].to_csv(pub/'priority_cash_disagreements.csv', index=False)
    report = dict(selection='Union of original ASR5bp and Ridge5bp holdings; no PnL/win-rate selection',
        source_sha256=sha(Path(__file__)),
        exposure_rows=len(all_exposures), unique_events=len(unique),
        by_strategy=all_exposures.strategy.value_counts().to_dict(),
        unique_issue_counts=unique.issues.value_counts().to_dict(),
        priority_cash_disagreements=int(unique.priority.eq(0).sum()),
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [gap_path]+[ROOT/r for r in BASELINES.values()]},
        output_sha256={p.name:sha(p) for p in out.glob('*.csv')},
        full_event_coverage_verified=False, strict_settlement_qualified=False)
    dump(pub/'event_exposure.json', report)
    return unique


def worker(symbol, date, output):
    import akshare as ak
    import socket
    socket.setdefaulttimeout(20)
    end = pd.Timestamp(date);start = end-pd.Timedelta(days=45)
    frame = ak.stock_zh_a_disclosure_report_cninfo(symbol=symbol[2:], market='沪深京', keyword='实施',
        start_date=start.strftime('%Y%m%d'), end_date=end.strftime('%Y%m%d'))
    dump(output, dict(symbol=symbol, factor_date=date,
        observed_at=datetime.now(timezone.utc).isoformat(), rows=frame.to_dict(orient='records')))


def collect():
    unique = registry()
    out = ROOT/'data_research/asr_v7/actions'
    manifest_path = out/'discovery_manifest.json'
    records = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    for event in unique[unique.priority.eq(0)].itertuples():
        name = event.symbol+'_'+event.factor_observed_date
        if any(r['name'] == name for r in records): continue
        entry = dict(name=name, symbol=event.symbol, factor_date=event.factor_observed_date, attempts=[],
                     documents=[], primary_reviewed=False)
        for attempt in [1, 2]:
            target = out/(name+f'__attempt{attempt}.json');log = target.with_suffix('.log')
            try:
                r = subprocess.run([sys.executable, __file__, '--worker', event.symbol,
                    '--date', event.factor_observed_date, '--output', str(target)],
                    capture_output=True, text=True, timeout=45)
                log.write_text(r.stdout+'\n'+r.stderr)
                if r.returncode: raise ValueError(r.stderr[-400:])
                value = json.loads(target.read_text())
                entry['attempts'].append(dict(ok=True, file=target.name, sha256=sha(target), log_sha256=sha(log)))
                break
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                if not log.exists(): log.write_text(str(exc))
                entry['attempts'].append(dict(ok=False, error=str(exc)[:500], log_sha256=sha(log)))
                value = None
        if value:
            for raw in value['rows']:
                title = re.sub('<[^>]+>', '', raw['公告标题'])
                if not re.search('权益分派|利润分配|分红派息', title): continue
                fields = parse_qs(urlsplit(raw['公告链接']).query)
                announcement_id = fields.get('announcementId', [''])[0]
                day = str(raw['公告时间'])[:10]
                if not announcement_id.isdigit() or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
                    raise ValueError('Unexpected disclosure metadata')
                url = f'https://static.cninfo.com.cn/finalpage/{day}/{announcement_id}.PDF'
                doc = dict(title=title, announcement_date=day, url=url, primary_reviewed=False)
                try:
                    path = fetch(event.symbol+'_'+announcement_id, url)
                    doc.update(file=str(path.relative_to(ROOT)), sha256=sha(path), fetched=True)
                    from pypdf import PdfReader
                    pages = [p.extract_text() or '' for p in PdfReader(path).pages]
                    path.with_suffix('.txt').write_text('\n'.join(f'PAGE {i+1}\n{t}' for i,t in enumerate(pages)))
                    doc['pages'] = len(pages)
                except (ValueError, OSError) as exc: doc.update(fetched=False, error=str(exc))
                entry['documents'].append(doc)
        records.append(entry);dump(manifest_path, records)
        print('ACTION DISCOVERY', name, 'documents', len(entry['documents']), flush=True)
    return records


if __name__ == '__main__':
    p = argparse.ArgumentParser();p.add_argument('--collect', action='store_true')
    p.add_argument('--worker');p.add_argument('--date');p.add_argument('--output');a = p.parse_args()
    if a.worker: worker(a.worker, a.date, a.output)
    elif a.collect: collect()
    else: registry()
