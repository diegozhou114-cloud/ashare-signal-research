"""独立采集AKShare研究数据；本地缓存不发布排名、不修改冻结模型。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
import argparse
import hashlib
import json
import multiprocessing
from datetime import datetime
from pathlib import Path
import uuid
import pandas as pd
import akshare_source as source
from data_sources import ROOT, CN
from data_v3 import atomic_text, latest_completed_day


def _query_worker(connection, function, args):
    try:
        connection.send((True, function(*args)))
    except Exception as exc:
        connection.send((False, f'{type(exc).__name__}: {exc}'))
    finally:
        connection.close()


def bounded_query(function, *args, timeout=45):
    """部分参考接口无timeout参数，使用独立进程限制整个查询时间。"""
    context = multiprocessing.get_context('spawn')
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_query_worker, args=(sender, function, args), daemon=True)
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout):
            raise TimeoutError(f'查询超过{timeout}秒')
        ok, value = receiver.recv()
        if not ok:
            raise RuntimeError(value)
        return value
    finally:
        receiver.close()
        if process.is_alive():
            process.terminate()
        process.join(5)
        if process.is_alive():
            process.kill()
            process.join(5)


def run(symbols=(), start='2021-01-01', end=None, references=False,
        include_announcements=False, suspension_date=None, timeout=45, output=None):
    completed = pd.Timestamp(latest_completed_day()).normalize()
    start = pd.Timestamp(start).normalize()
    requested_end = pd.Timestamp(end).normalize() if end else completed
    end = min(requested_end, completed)
    if start > end:
        raise ValueError('开始日期晚于已完成的截止日')
    symbols = list(dict.fromkeys(symbols))
    if any(not source.is_main(s) and s != 'sh000300' for s in symbols):
        raise ValueError('股票范围仅限沪深主板；基准为sh000300')
    if timeout <= 0:
        raise ValueError('查询时限必须大于0')
    if suspension_date and pd.Timestamp(suspension_date) > completed:
        raise ValueError('停牌核查日期晚于已完成交易日')
    run_id = datetime.now(CN).strftime('%Y%m%dT%H%M%S') + '_' + uuid.uuid4().hex[:6]
    directory = Path(output or ROOT / 'data_akshare') / run_id
    directory.mkdir(parents=True)
    manifest = {'run_id': run_id, 'retrieved_at': datetime.now(CN).isoformat(),
                'akshare_version': source.client().__version__, 'symbols': symbols,
                'start': str(start.date()), 'requested_end': str(requested_end.date()),
                'effective_end': str(end.date()), 'tasks': {},
                'historical_universe_complete': False, 'historical_st_complete': False,
                'model_changed': False, 'live_trading_approved': False,
                'note': '参考快照不是历史股票池；公告空表不代表无ST；未知状态不生成交易资格'}

    def save_manifest():
        errors = sum(not x['ok'] for x in manifest['tasks'].values())
        manifest['status'] = 'PARTIAL_RESEARCH_ONLY' if errors else 'COLLECTED_RESEARCH_ONLY'
        manifest['errors'] = errors
        atomic_text(directory / 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))

    def collect(name, function, *args, transform=None):
        print(f'采集 {name}', flush=True)
        try:
            frame = bounded_query(function, *args, timeout=timeout)
            # 保留接口返回快照；本地筛选结果单独保存，便于复查。
            text = frame.to_csv(index=False)
            atomic_text(directory / f'{name}.csv', text)
            record = {'ok': True, 'rows': len(frame), 'file': f'{name}.csv',
                      'sha256': hashlib.sha256(text.encode()).hexdigest()}
            if 'source_query' in frame.attrs:
                record['source_query'] = frame.attrs['source_query']
            if name.startswith('bars_'):
                record.update({'source': str(frame.source.iloc[0]),
                               'first': str(frame.day.min().date()), 'last': str(frame.day.max().date()),
                               'volume_unit': 'shares', 'amount_unit': 'CNY',
                               'missing_dates_explained': False})
            if transform:
                derived = transform(frame)
                atomic_text(directory / f'{name}_derived.csv', derived.to_csv(index=False))
                record['derived_rows'] = len(derived)
            manifest['tasks'][name] = record
        except Exception as exc:
            manifest['tasks'][name] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'[:500]}
        save_manifest()

    if references:
        for name in source.REFERENCE_CALLS:
            collect(name, source.reference, name,
                    transform=source.name_events if name == 'sz_name_changes' else None)
    for symbol in symbols:
        collect(f'bars_{symbol}', source.history, symbol, str(start.date()), str(end.date()))
        if include_announcements and symbol != 'sh000300':
            collect(f'announcements_{symbol}', source.announcements, symbol, str(start.date()), str(end.date()))
    if suspension_date:
        collect('suspensions', source.suspension_query, suspension_date,
                transform=lambda frame: source.suspensions_on(frame, suspension_date))
    save_manifest()
    summary = dict(manifest, cache_directory=str(directory.relative_to(ROOT)) if directory.is_relative_to(ROOT) else str(directory))
    # 仅摘要进入仓库；原始行情和参考快照由.gitignore排除。
    atomic_text(ROOT / 'reports_v3/akshare_connection.json', json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbols', default='', help='sh600000,sz000004等；明确指定采集范围')
    parser.add_argument('--start', default='2021-01-01')
    parser.add_argument('--end')
    parser.add_argument('--references', action='store_true')
    parser.add_argument('--announcements', action='store_true')
    parser.add_argument('--suspensions', metavar='YYYY-MM-DD')
    parser.add_argument('--timeout', type=float, default=45)
    args = parser.parse_args()
    symbols = [s.strip() for s in args.symbols.split(',') if s.strip()]
    if not symbols and not args.references and not args.suspensions:
        parser.error('至少指定股票、参考资料或停牌核查日期')
    result = run(symbols, args.start, args.end, args.references, args.announcements,
                 args.suspensions, args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
