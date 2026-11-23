"""ASR data entry point: automatic raw-source fallback, fixed training factors."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

from asr_akshare_router_live import DataRouter
from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_sina_factors_v79 import canonical_bars, collect_one, normalize_factor_response


class ASRDataClient:
    def __init__(self, directory, factor_profile=None):
        self.directory = Path(directory).resolve()
        self.router = DataRouter(self.directory / 'vendor')
        self.factor_cache, self.factor_date, self.factor_unavailable = {}, None, None
        if factor_profile is not None:
            protocol = ROOT / factor_profile
            profile = json.loads(protocol.read_text())
            summary = json.loads((ROOT / profile['report_directory'] / 'summary.json').read_text())
            if not summary['source_complete'] or summary['spec_sha256'] != sha(protocol):
                raise ValueError('Complete registered factor cache required')
            self.factor_cache = {r['symbol']:r for r in summary['records']}
            self.factor_date = profile['end']

    def fetch(self, symbol, start, end):
        selected, route = self.router.fetch(symbol, start, end)
        directory = self.directory / 'canonical' / symbol
        directory.mkdir(parents=True, exist_ok=False)
        result = dict(symbol=symbol, start=start, end=end, ok=False,
                      raw_provider=route['selected_provider'], factor_provider='akshare_sina',
                      adjustment='raw_OHLC_times_asof_unrounded_Sina_hfq_factor',
                      historical_st_complete=False, historical_pit_complete=False,
                      current_complete_exchange_eligibility_certified=False, qualified_win_rate=None)
        if selected is None:
            result['reason'] = 'ALL_RAW_PROVIDERS_FAILED'
        else:
            try:
                if self.factor_date == end and symbol in self.factor_cache:
                    cached = self.factor_cache[symbol]
                    if sha(cached['factors']) != cached['factors_sha256'] or sha(ROOT/cached['source_response']) != cached['source_response_sha256']:
                        raise ValueError('Changed registered factor cache')
                    factors = normalize_factor_response((ROOT/cached['source_response']).read_text(), symbol)
                    if not factors.equals(pd.read_parquet(cached['factors'])):
                        raise ValueError('Cached factors differ from original source')
                    result['factor_origin'] = 'REGISTERED_SAME_DATE_CACHE'
                    result['factor_source_sha256'] = cached['source_response_sha256']
                elif selected['provider'] == 'akshare_sina':
                    paths = list(Path(selected['bars']).parent.glob('http/*/request.json'))
                    sources = [p.with_name('response.bin') for p in paths if urlparse(json.loads(p.read_text())['url']).path.endswith('/hfq.js')]
                    if len(sources) != 1:
                        raise ValueError('Raw-source factor receipt missing')
                    factors = normalize_factor_response(sources[0].read_text(), symbol)
                    result['factor_origin'] = 'SAME_SINA_RESPONSE_SET'
                    result['factor_source_sha256'] = sha(sources[0])
                elif self.factor_unavailable is not None:
                    raise ValueError('Factor source unavailable for this run: ' + self.factor_unavailable)
                else:
                    source = collect_one(self.directory / 'factors' / symbol, symbol)
                    if not source['ok']:
                        error_type = source.get('error_type', 'UNKNOWN_FAILURE')
                        if error_type in ('AccessRestricted','HARD_DEADLINE','Timeout','ReadTimeout','ConnectTimeout','ConnectionError','HTTPError','SSLError','WORKER_EXIT'):
                            self.factor_unavailable = error_type
                            self.router.unavailable['akshare_sina'] = error_type
                        raise ValueError('Factor source failed: ' + error_type)
                    factors = pd.read_parquet(source['factors'])
                    result['factor_origin'] = 'NEW_BOUNDED_SINA_FACTOR_CALL'
                    result['factor_source_sha256'] = source['source_response_sha256']
                if sha(selected['bars']) != selected['bars_sha256']:
                    raise ValueError('Changed raw-source bars')
                bars = canonical_bars(pd.read_parquet(selected['bars']), factors, end)
                path = directory / 'bars.parquet'; bars.to_parquet(path,index=False)
                result.update(ok=True, bars=str(path), bars_sha256=sha(path), rows=len(bars),
                              raw_source_sha256=selected['bars_sha256'], provider_name=selected.get('provider_name'))
            except (ValueError, KeyError) as error:
                result.update(reason='CANONICAL_FACTOR_OR_SOURCE_VALIDATION_FAILED', error=str(error))
        write_json(directory / 'result.json', result)
        return result


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol',required=True)
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--factor-profile',help='Optional complete registered same-date factor snapshot')
    args=parser.parse_args()
    result=ASRDataClient(args.output,args.factor_profile).fetch(args.symbol,args.start,args.end)
    print(json.dumps(result,ensure_ascii=False));raise SystemExit(0 if result['ok'] else 2)
