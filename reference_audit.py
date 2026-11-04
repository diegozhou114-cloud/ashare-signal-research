"""从可核验快照构造证券身份候选及逐日简称证据；不授予回测/交易资格。"""
import argparse
import hashlib
import json
import unicodedata
from datetime import datetime
from pathlib import Path
import uuid
import pandas as pd
from akshare_source import name_events, name_state
from data_sources import ROOT, CN, is_main
from data_v3 import atomic_text


TABLES = {
    'sh_listed': ('sh', '证券代码', '证券简称', '上市日期', None),
    'sz_listed': ('sz', 'A股代码', 'A股简称', 'A股上市日期', None),
    'sh_delisted_raw': ('sh', 'A_STOCK_CODE', 'COMPANY_ABBR', 'LIST_DATE', 'DELIST_DATE'),
    'sz_delisted': ('sz', '证券代码', '证券简称', '上市日期', '终止上市日期'),
}


def canonical_name(value):
    if pd.isna(value):
        return ''
    return ''.join(unicodedata.normalize('NFKC', str(value)).upper().split())


def read_snapshot(directory):
    """必须使用成功采集、行数与指纹相符的原始表，拒绝旧的公司代码表。"""
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text())
    frames = {}
    for name in [*TABLES, 'sz_name_changes']:
        task = manifest['tasks'].get(name, {})
        if task.get('ok') is not True or task.get('file') != f'{name}.csv':
            raise ValueError(f'{name}未成功采集；请重新运行--references')
        payload = (directory / task['file']).read_bytes()
        if hashlib.sha256(payload).hexdigest() != task['sha256']:
            raise ValueError(f'{name}指纹不符')
        frame = pd.read_csv(directory / task['file'], dtype=str)
        if len(frame) != task['rows'] or frame.empty:
            raise ValueError(f'{name}行数不符或为空')
        frames[name] = frame
    return manifest, frames


def security_master(frames, retrieved_at):
    """保留ST及退市证券和冲突行；上市区间只是来源证据，非完整证券主数据。"""
    observed = pd.Timestamp(retrieved_at).date()
    rows = []
    for source, (exchange, code, name, listed, delisted) in TABLES.items():
        frame = frames[source]
        for i, raw in frame.iterrows():
            symbol = exchange + str(raw[code]).zfill(6)
            if not is_main(symbol):
                continue
            if source == 'sz_listed' and raw['板块'] != '主板':
                continue
            if source == 'sh_delisted_raw' and (str(raw['STOCK_TYPE']) != '1' or str(raw['LIST_BOARD']) != '1'):
                continue
            start = pd.to_datetime(raw[listed], errors='coerce')
            end = pd.to_datetime(raw[delisted], errors='coerce') if delisted else pd.NaT
            issues = []
            if pd.isna(start):
                issues.append('missing_listing_date')
            elif start.date() > observed:
                issues.append('future_listing_date')
            if delisted and pd.isna(end):
                issues.append('missing_delisting_date')
            if pd.notna(end) and (pd.isna(start) or end < start or end.date() > observed):
                issues.append('invalid_delisting_date')
            rows.append({'symbol': symbol, 'provider_name': raw[name], 'listing_date': start,
                         'delisting_date': end, 'snapshot_status': 'delisted' if delisted else 'listed',
                         'source_table': source, 'source_row': i + 1, 'retrieved_at': retrieved_at,
                         'identity_issues': '|'.join(issues), 'historical_identity_verified': False})
    # 名称证据中独有的旧代码也保留，不能因主数据缺失而静默丢失历史证券。
    known = {row['symbol'] for row in rows}
    for i, raw in frames['sz_name_changes'].iterrows():
        symbol = 'sz' + str(raw['证券代码']).zfill(6)
        if is_main(symbol) and symbol not in known:
            rows.append({'symbol': symbol, 'provider_name': pd.NA, 'listing_date': pd.NaT,
                         'delisting_date': pd.NaT, 'snapshot_status': 'unknown',
                         'source_table': 'sz_name_changes_only', 'source_row': i + 1,
                         'retrieved_at': retrieved_at,
                         'identity_issues': 'missing_security_identity|missing_listing_date',
                         'historical_identity_verified': False})
            known.add(symbol)
    master = pd.DataFrame(rows)
    if master.empty:
        raise ValueError('没有主板证券身份候选')
    repeated = master.symbol.duplicated(keep=False)
    master.loc[repeated, 'identity_issues'] = master.loc[repeated, 'identity_issues'].map(
        lambda value: '|'.join(filter(None, [value, 'multiple_identity_records'])))
    master['snapshot_name_state'] = master.provider_name.map(name_state)
    return master.sort_values(['symbol', 'source_table']).reset_index(drop=True)


def audited_name_events(frame):
    events = name_events(frame)
    if events.effective_date.isna().any():
        raise ValueError('简称变更缺少生效日期')
    events['name_chain_issue'] = ''
    for _, group in events.groupby('symbol'):
        previous = group.after_name.map(canonical_name).shift()
        mismatch = previous.notna() & previous.ne(group.before_name.map(canonical_name))
        missing = group.before_name.map(canonical_name).eq('') | group.after_name.map(canonical_name).eq('')
        events.loc[group.index[mismatch | missing], 'name_chain_issue'] = 'name_chain_gap'
        duplicate = group.effective_date.duplicated(keep=False)
        events.loc[group.index[duplicate], 'name_chain_issue'] = 'same_day_multiple_events'
    return events


def daily_evidence(master, events, date):
    """只向后查询已生效简称证据；不从当前名/下一次变更前简称倒推初始状态。"""
    date = pd.Timestamp(date).normalize()
    result = master.copy()
    observed = pd.to_datetime(result.retrieved_at).map(lambda value: value.date())
    if (observed < date.date()).any():
        raise ValueError('核查日不能晚于参考快照日期')
    result['date'] = date
    before = result.listing_date.notna() & (date < result.listing_date)
    after = result.delisting_date.notna() & (date >= result.delisting_date)
    result['listing_evidence'] = 'within_reported_interval'
    result.loc[before, 'listing_evidence'] = 'before_reported_listing'
    result.loc[after, 'listing_evidence'] = 'on_or_after_reported_delisting'
    result.loc[result.identity_issues.ne(''), 'listing_evidence'] = 'ambiguous_identity'
    # provider_name与snapshot_name_state是访问时点信息，不进入逐日证据表。
    result = result.drop(columns=['provider_name', 'snapshot_name_state'])
    past = events[events.effective_date <= date].copy()
    last = past.drop_duplicates('symbol', keep='last').set_index('symbol')
    conflicts = set(past.loc[past.name_chain_issue.ne(''), 'symbol'])
    result['name_effective_date'] = result.symbol.map(last.effective_date)
    result['observed_name'] = result.symbol.map(last.after_name)
    result['name_evidence'] = result.symbol.map(last.after_name_state).fillna('unknown')
    result['name_chain_uncertain'] = result.symbol.isin(conflicts)
    result.loc[result.name_chain_uncertain, 'name_evidence'] = 'uncertain_name_chain'
    result['publication_time_verified'] = False
    result['historical_st_complete'] = False
    result['backtest_eligible'] = False
    return result


def run(snapshot, dates):
    manifest, frames = read_snapshot(snapshot)
    master = security_master(frames, manifest['retrieved_at'])
    events = audited_name_events(frames['sz_name_changes'])
    dates = sorted(set(str(pd.Timestamp(date).date()) for date in dates))
    if not dates:
        raise ValueError('至少指定一个核查日')
    daily = pd.concat([daily_evidence(master, events, date) for date in dates], ignore_index=True)
    run_id = datetime.now(CN).strftime('%Y%m%dT%H%M%S') + '_' + uuid.uuid4().hex[:6]
    out = ROOT / 'data_akshare' / ('reference_audit_' + run_id)
    out.mkdir(parents=True)
    outputs = {}
    for name, frame in [('security_master', master), ('name_events', events), ('daily_evidence', daily)]:
        text = frame.to_csv(index=False)
        atomic_text(out / f'{name}.csv', text)
        outputs[name] = {'file': f'{name}.csv', 'rows': len(frame),
                         'sha256': hashlib.sha256(text.encode()).hexdigest()}
    report = {'generated_at': datetime.now(CN).isoformat(), 'status': 'REFERENCE_AUDIT_ONLY_BLOCKED',
              'input_run_id': manifest['run_id'], 'input_retrieved_at': manifest['retrieved_at'],
              'input_tables': {key: manifest['tasks'][key] for key in frames},
              'master_rows': len(master), 'unique_symbols': master.symbol.nunique(),
              'by_source': master.source_table.value_counts().to_dict(),
              'identity_issue_rows': int(master.identity_issues.ne('').sum()),
              'unresolved_identity_symbols': sorted(set(master.loc[master.identity_issues.ne(''), 'symbol'])),
              'name_events': len(events), 'name_symbols': events.symbol.nunique(),
              'name_chain_issue_events': int(events.name_chain_issue.ne('').sum()),
              'daily': {date: {'rows': len(group), 'listing_evidence': group.listing_evidence.value_counts().to_dict(),
                               'name_evidence': group.name_evidence.value_counts().to_dict(),
                               'backtest_eligible': int(group.backtest_eligible.sum())}
                        for date, group in daily.groupby(daily.date.dt.strftime('%Y-%m-%d'))},
              'outputs': outputs, 'cache_directory': str(out.relative_to(ROOT)),
              'historical_universe_complete': False, 'historical_st_complete': False,
              'model_changed': False, 'metrics_recomputed': False, 'live_trading_approved': False,
              'limitations': ['主数据仅为四类身份来源与简称记录旧代码的并集，未证明全部历史证券、变码或重新上市已覆盖',
                              '退市日期不是最后交易日；来源日期和历史身份尚未逐一核实',
                              '简称链连续不证明事件完整；未见风险名不等于历史非ST',
                              '简称表是事后检索证据，尚未核实当时公告披露时间',
                              '沪市简称历史尚未重建；逐日结果仅用于核查，全部禁止进入合格回测池']}
    atomic_text(out / 'audit.json', json.dumps(report, ensure_ascii=False, indent=2))
    atomic_text(ROOT / 'reports_v3/reference_audit.json', json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True, help='包含成功参考表的采集目录')
    parser.add_argument('--dates', required=True, help='逗号分隔的历史核查日')
    args = parser.parse_args()
    print(json.dumps(run(args.snapshot, args.dates.split(',')), ensure_ascii=False, indent=2))
