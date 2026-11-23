"""Separate source-repair trial: extended raw actual amount + current Tencent hfq."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from importlib.metadata import version
import hashlib
import json
from pathlib import Path
import re
import subprocess

import joblib
import pandas as pd
import requests

from asr_forward_v53 import (ROOT, LOCAL, Receipts, sha, write_json, current_session,
    check_quote_clock, main_board, name_reason, normalize_pair, feature_row, score_same_input)

SPEC = ROOT/'research/asr_v53_tencent_capture.json'


def parse_bars(text, symbol, mode, day, start='2025-01-01'):
    payload = json.loads(text[text.index('{'):])['data'][symbol]
    key = 'day' if mode == 'raw' else 'hfqday'
    values = payload[key]
    if not values or any(len(row) < (9 if mode == 'raw' else 6) for row in values):
        raise ValueError('Required Tencent schema absent; no amount proxy')
    if any(row[0] > day for row in values):
        raise ValueError('Future source bars')
    rows = []
    for row in values:
        if row[0] >= start:
            rows.append(dict(日期=row[0], 股票代码=symbol[2:], 开盘=float(row[1]), 收盘=float(row[2]),
                最高=float(row[3]), 最低=float(row[4]), 成交量=float(row[5]),
                成交额=float(row[8])*10000 if mode == 'raw' else 0.))
    return pd.DataFrame(rows)


def run(day):
    import akshare as ak
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    assert SPEC.read_bytes() == subprocess.check_output(['git', 'show', commit+':'+str(SPEC.relative_to(ROOT))], cwd=ROOT)
    for name, digest in spec['frozen_sha256'].items():
        assert sha(ROOT/name) == digest, name
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT), name
    for package, expected in spec['runtime'].items(): assert version(package) == expected, package
    current_session(day, datetime.now(timezone.utc))
    data = ROOT/'data_research/asr_v53/tencent_forward'/day
    pub = ROOT/'reports_v3/asr_v53/tencent_forward'/day
    if data.exists() or pub.exists(): raise FileExistsError('Date reserved; preserve prior success/failure')
    data.mkdir(parents=True, exist_ok=False); pub.mkdir(parents=True, exist_ok=False)
    result = dict(phase='v53-tencent-source-repair-prospective-capture', signal_date=day,
        registration_commit=commit, spec_sha256=sha(SPEC), started_at=datetime.now(timezone.utc).isoformat(),
        status='PAPER_ONLY_BLOCKED', capture_complete=False, qualified_win_rate=None, whole_history_net_metrics=None,
        model_retrained=False, parameter_search=False, new_market_replay=False, future_returns_observed=False,
        strict_pit_qualified=False, actual_broker_reconciled=False, historical_accounts_modified=False,
        source_change='Tencent hfq OHLC; extended raw volume HANDS and amount 10000 CNY, source reported amount rounded',
        original_eastmoney_attempt_preserved=True)
    try:
        bundles = {name: joblib.load(ROOT/row['file']) for name, row in spec['models'].items()}
        assert all(b['fold']['test_end'] < day for b in bundles.values())
        with Receipts(data/'http') as client:
            def quote():
                r = requests.get('https://qt.gtimg.cn/q=sh000300,sz000001')
                return {s: body.split('~')[30] for s, body in re.findall(r'v_(\w+)="([^"]*)"', r.content.decode('gbk')) if len(body.split('~')) > 30}
            clocks = client.call('quote_clock', quote)
            check_quote_clock(clocks, day, datetime.now(timezone.utc)); result['provider_clocks'] = clocks
            def benchmark():
                r = requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get', params={'param':'sh000300,day,,,600,hfq'})
                return r.json()['data']['sh000300']['day']
            sessions = client.call('benchmark', benchmark)
            assert sessions[-1][0] == day, 'Stale benchmark'
            write_json(data/'benchmark.json', sessions)
            sh = client.call('listed_sh', lambda: ak.stock_info_sh_name_code(symbol='主板A股'))
            sz = client.call('listed_sz', lambda: ak.stock_info_sz_name_code(symbol='A股列表'))
            assert len(sh) >= 1000 and len(sz) >= 1000
            receipt = json.loads((data/'http/listed_sh/receipts.json').read_text())[0]
            assert int(json.loads((ROOT/receipt['file']).read_text())['pageHelp']['total']) == len(sh)
            universe = []
            for exchange, frame, code, name, date in [('sh',sh,'证券代码','证券简称','上市日期'),('sz',sz,'A股代码','A股简称','A股上市日期')]:
                frame.to_csv(data/('listed_'+exchange+'.csv'),index=False)
                for row in frame.to_dict('records'):
                    symbol = exchange+str(row[code]).zfill(6)
                    reason = 'OUTSIDE_MAIN_BOARD' if not main_board(symbol) else name_reason(row[name])
                    if not reason and (pd.isna(row[date]) or pd.Timestamp(row[date]) > pd.Timestamp(day)):
                        reason = 'UNKNOWN_OR_FUTURE_LIST_DATE'
                    universe.append(dict(symbol=symbol, name=str(row[name]), reason=reason))
            universe.sort(key=lambda r:r['symbol'])
            assert len({r['symbol'] for r in universe}) == len(universe)
            write_json(pub/'universe.json',universe)
            candidates = [r for r in universe if r['reason'] is None]
            result.update(listed_rows=len(universe),main_board_rows=sum(main_board(r['symbol']) for r in universe),
                          name_eligible_requested=len(candidates),names_only_not_complete_risk_evidence=True)
            (data/'bars').mkdir()

            def collect(row):
                symbol=row['symbol']; errors=[]
                for attempt in range(1,spec['attempts_per_symbol']+1):
                    try:
                        parsed={}
                        for mode in ['raw','hfq']:
                            def fetch():
                                if mode == 'raw':
                                    r = requests.get('https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get',
                                        params={'_var':'kline_day2025','param':symbol+',day,2025-01-01,'+day+',640,','r':'0.8205512681390605'})
                                else:
                                    r = requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',params={'param':symbol+',day,,,600,hfq'})
                                return parse_bars(r.text,symbol,mode,day)
                            parsed[mode]=client.call(f'{symbol}/attempt{attempt}/{mode}',fetch)
                        b=normalize_pair(parsed['raw'],parsed['hfq'],day)
                        target=data/'bars'/(symbol+'.parquet'); b.to_parquet(target,index=False)
                        values,reason=feature_row(b,day)
                        record=dict(symbol=symbol,ok=True,eligible=reason is None,reason=reason,rows=len(b),last_date=b.date.iloc[-1],
                            bars_file=str(target.relative_to(ROOT)),bars_sha256=sha(target),attempt=attempt,errors=errors)
                        if values is not None:
                            values['date'],values['symbol'],values['turnover20']=day,symbol,float(b.amount.tail(20).mean())
                        return record,values
                    except Exception as exc: errors.append(dict(attempt=attempt,error=type(exc).__name__+': '+str(exc)[:500]))
                return dict(symbol=symbol,ok=False,eligible=False,reason='SOURCE_OR_SCHEMA_FAILURE',errors=errors),None

            rows=[]; frames=[]
            with (data/'outcomes.jsonl').open('x') as ledger,ThreadPoolExecutor(max_workers=spec['workers']) as pool:
                futures=[pool.submit(collect,row) for row in candidates]
                for future in as_completed(futures):
                    row,values=future.result(); rows.append(row)
                    ledger.write(json.dumps(row,ensure_ascii=False)+'\n');ledger.flush()
                    if values is not None:frames.append(values)
                    if len(rows)%100 == 0 or len(rows)==len(candidates):
                        print('COLLECT',len(rows),'/',len(candidates),'failed',sum(not r['ok'] for r in rows),'eligible',len(frames),flush=True)
        rows.sort(key=lambda r:r['symbol']);write_json(pub/'outcomes.json',rows)
        result.update(attempted=len(rows),source_success=sum(r['ok'] for r in rows),source_failed=sum(not r['ok'] for r in rows),feature_eligible=len(frames))
        if result['source_failed'] or len(rows)!=len(candidates):raise ValueError('Incomplete source collection; no full-pool signal')
        if not frames:raise ValueError('No common candidates')
        current_session(day,datetime.now(timezone.utc))
        x=pd.concat(frames,ignore_index=True).sort_values('symbol').reset_index(drop=True)
        x.to_parquet(data/'features.parquet',index=False)
        common=dict(file=str((data/'features.parquet').relative_to(ROOT)),sha256=sha(data/'features.parquet'),candidates=len(x),
                    symbol_sha256=hashlib.sha256(('\n'.join(x.symbol)+'\n').encode()).hexdigest())
        result['common_input']=common;result['rankings']={}
        for name,ranking in score_same_input(x,bundles).items():
            target=pub/(name+'_ranking.csv');ranking.to_csv(target,index=False)
            ranking.head(spec['top_k']).to_csv(pub/(name+'_top20.csv'),index=False)
            result['rankings'][name]=dict(file=str(target.relative_to(ROOT)),sha256=sha(target),candidates=len(ranking),
                common_input_sha256=common['sha256'],model_sha256=sha(ROOT/spec['models'][name]['file']))
        result['capture_complete']=True
    except Exception as exc:
        result['failure']=type(exc).__name__+': '+str(exc)[:800]
        print('CAPTURE_BLOCKED',result['failure'],flush=True)
    finally:
        result['finished_at']=datetime.now(timezone.utc).isoformat()
        files=sorted(p for p in data.rglob('*') if p.is_file())+sorted(p for p in pub.rglob('*') if p.is_file())
        result['evidence_sha256']={str(p.relative_to(ROOT)):sha(p) for p in files}
        write_json(pub/'capture.json',result)
    print('CAPTURE_COMPLETE',result['capture_complete'],flush=True)
    return result


if __name__=='__main__':
    raise SystemExit(0 if run(datetime.now(LOCAL).date().isoformat())['capture_complete'] else 2)
