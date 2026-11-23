"""Check AKShare's Tencent raw-data endpoint against saved Sina overlap."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd
import requests
from requests.adapters import HTTPAdapter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_forward_tencent_v53 import parse_bars

URL = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def worker(protocol, index):
    spec = json.loads((ROOT / protocol).read_bytes())
    target = spec['requests'][index]
    symbol = target['symbol']
    directory = ROOT / spec['data_directory']
    receipt = dict(symbol=symbol, params=target['params'], started_at=datetime.now(timezone.utc).isoformat())
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.mount('https://', HTTPAdapter(max_retries=0))
            with session.get(URL, params=target['params'], timeout=(3, 5), allow_redirects=False, stream=True) as response:
                receipt['http_status'] = response.status_code
                receipt['http_date'] = response.headers.get('Date')
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > 2 * 1024 * 1024:
                        raise ValueError('Raw response too large')
        wire = directory / (symbol + '.bin')
        with wire.open('xb') as stream:
            stream.write(payload)
        receipt.update(response_file=str(wire.relative_to(ROOT)), response_sha256=sha(wire))
        text = payload.decode('utf-8', errors='replace').strip()
        if receipt['http_status'] in (401,403,429) or 300 <= receipt['http_status'] < 400 or re.search(
                r'waf\.tencent\.com|captcha|^<!doctype html|^<html', text, re.IGNORECASE):
            receipt['access_restricted'] = True
            raise ValueError('Source refused access or returned a verification page')
        if receipt['http_status'] != 200:
            raise ValueError('Unexpected HTTP status')
        prefix = target['params']['_var'] + '='
        if not text.startswith(prefix):
            raise ValueError('Unexpected response envelope')
        envelope = json.loads(text[len(prefix):].removesuffix(';'))
        if envelope.get('code') != 0 or set(envelope.get('data', {})) != {symbol}:
            raise ValueError('Unexpected response identity')
        bars = parse_bars(text, symbol, 'raw', spec['day'], spec['start'])
        bars = bars.rename(columns={'日期':'date','开盘':'raw_open','收盘':'raw_close','最高':'raw_high',
            '最低':'raw_low','成交量':'volume','成交额':'amount'}).drop(columns='股票代码')
        columns = ['raw_open','raw_close','raw_high','raw_low']
        if bars.empty or not bars.date.is_unique or not bars.date.is_monotonic_increasing or not (
            bars[columns].gt(0).all().all() and bars[['volume','amount']].gt(0).all().all() and
            bars.raw_high.ge(bars[columns].max(axis=1)).all() and bars.raw_low.le(bars[columns].min(axis=1)).all()
        ):
            raise ValueError('Invalid raw dates or OHLC/volume/amount')
        reference = pd.read_parquet(ROOT / target['sina_reference'])
        overlap = bars.merge(reference[['date',*columns,'volume','amount']], on='date', suffixes=('_tx','_sina'))
        deviations = {c:float((overlap[c+'_tx'] - overlap[c+'_sina']).abs().max()) for c in [*columns,'volume','amount']}
        if len(overlap) < 251:
            raise ValueError('Insufficient overlap with independently captured history')
        receipt.update(parsed=True, rows=len(bars), overlap_rows=len(overlap), first_session=bars.date.iloc[0],
            last_session=bars.date.iloc[-1], current_session_present=bars.date.iloc[-1] == spec['day'],
            latest_raw_close=float(bars.raw_close.iloc[-1]), latest_volume_hands=float(bars.volume.iloc[-1]),
            latest_amount_cny=float(bars.amount.iloc[-1]), max_abs_difference=deviations,
            exact_overlap_all_frozen_fields=all(v == 0 for v in deviations.values()))
    except Exception as error:
        receipt.update(parsed=False, error_type=type(error).__name__, error=str(error))
    receipt['finished_at'] = datetime.now(timezone.utc).isoformat()
    write(directory / (symbol + '_receipt.json'), receipt)


def run(protocol):
    path = ROOT / protocol
    spec = json.loads(path.read_bytes())
    if subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) != path.read_bytes():
        raise ValueError('Unregistered probe')
    for filename, digest in spec['frozen_sha256'].items():
        if sha(ROOT / filename) != digest:
            raise ValueError('Changed probe input: ' + filename)
    directory = ROOT / spec['data_directory']
    public = ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    assert len(spec['requests']) == spec['maximum_requests'] == 2
    records = []
    for index,target in enumerate(spec['requests']):
        try:
            subprocess.run([sys.executable,__file__,'worker',protocol,str(index)],check=True,timeout=12)
            record = json.loads((directory / (target['symbol'] + '_receipt.json')).read_bytes())
        except subprocess.TimeoutExpired:
            record = dict(symbol=target['symbol'],parsed=False,error_type='HARD_DEADLINE',child_reaped=True)
        records.append(record)
        if record.get('access_restricted') or not record['parsed']:
            break
    report = dict(protocol_sha256=sha(path),records=records,requests_attempted=len(records),
        candidate_only=True,qualified_third_source=False,rankings_generated=False,qualified_win_rate=None)
    write(public / 'probe.json', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'worker':
        worker(sys.argv[2],int(sys.argv[3]))
    else:
        run(sys.argv[1])
