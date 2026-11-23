"""Independent arithmetic/identity audit; does not import or rerun v94 executor."""
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import gzip
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json


def read(path):
    return json.loads(Path(path).read_text())


def dec(x):
    return Decimal(str(x))


def cents(x):
    return x.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def verify(protocol):
    spec = read(ROOT/protocol)
    public = ROOT/spec['report_directory']
    summary = read(public/'summary.json'); cases = read(public/'case_results.json')
    assert summary['execution_error'] is None and summary['completed_case_records'] == len(cases) == 6030
    assert summary['protocol_sha256'] == sha(ROOT/protocol)
    for p,d in {**spec['frozen_sha256'],**summary['output_sha256']}.items():
        assert sha(ROOT/p) == d,p
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    sessions = sessions[(sessions>=spec['start'])&(sessions<=spec['end'])]
    scores = pd.read_parquet(ROOT/spec['scores'])
    ranks = {}
    for model in spec['models']:
        ordered = scores.sort_values(['date',model,'symbol'],ascending=[True,False,True])
        ranks[model] = {str(d.date()):g.head(20)[['symbol',model]].to_records(index=False).tolist()
                        for d,g in ordered.groupby('date')}
    manifest = read(ROOT/'data_research/asr_v8/manifest.json')
    sources = {r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    cache = OrderedDict()

    def price(symbol,day):
        if symbol not in cache:
            source = sources[symbol]; path = ROOT/'data_research/asr_v8'/source['file']
            assert sha(path) == source['sha256'],symbol
            cache[symbol] = pd.read_parquet(path,columns=['date','raw_open']).set_index('date')
        cache.move_to_end(symbol)
        while len(cache)>96:
            cache.popitem(last=False)
        return dec(cache[symbol].at[pd.Timestamp(day),'raw_open'])

    expected_keys = [(str(sessions[i].date()),model,bps) for i in range(0,len(sessions),5)
                     for bps in spec['cost_scenarios_bps'] for model in spec['models']]
    assert [(r['signal_date'],r['model'],r['slippage_bps']) for r in cases] == expected_keys
    totals = dict(case_records=0,mature_cases=0,immature_cases=0,filled_orders_checked=0,
                  resolved_cash_and_batch_pnl_checks=0,unresolved_returns_preserved=0,
                  original_candidate_rankings_checked=0)
    with gzip.open(ROOT/spec['data_directory']/'cases.jsonl.gz','rt') as stream:
        for index,line in enumerate(stream):
            detail = json.loads(line); result = detail['result']; assert result == cases[index]
            totals['case_records'] += 1
            anchor = pd.Timestamp(result['signal_date']); i = sessions.get_loc(anchor)
            if result['state']=='IMMATURE_H5_AT_FROZEN_END':
                assert i+6 >= len(sessions) and result['net_return'] is None
                totals['immature_cases'] += 1
                continue
            assert i+6<len(sessions); totals['mature_cases'] += 1
            expected = ranks[result['model']].get(result['signal_date'],[])
            candidates = detail['candidates']
            assert len(candidates) == len(expected) == result['selected_count']
            for rank,(candidate,(symbol,score)) in enumerate(zip(candidates,expected),1):
                assert (candidate['symbol'],candidate['rank'],candidate['score']) == (symbol,rank,score)
                assert candidate['entry_date'] == str(sessions[i+1].date())
            totals['original_candidate_rankings_checked'] += 1
            for order in detail['orders']:
                if not order['filled_qty']:
                    continue
                side,day,qty = order['side'],pd.Timestamp(order['date']),order['filled_qty']
                assert day == sessions[i+(1 if side=='buy' else 6)]
                assert isinstance(qty,int) and qty>0
                if side=='buy':
                    assert qty%100==0
                raw = price(order['symbol'],order['date'])
                multiplier = Decimal(1)+(1 if side=='buy' else -1)*dec(result['slippage_bps'])/10000
                assert dec(order['price']) == raw*multiplier
                value = dec(order['price'])*qty
                commission = max(Decimal(5),cents(value*Decimal('.0003')))
                transfer = cents(value*(Decimal('.00001') if day>=pd.Timestamp('2022-04-29') else Decimal('.00002')))
                stamp = cents(value*(Decimal('.0005') if day>=pd.Timestamp('2023-08-28') else Decimal('.001'))) if side=='sell' else Decimal(0)
                assert dec(order['fees']) == commission+transfer+stamp
                assert dec(order['notional']) == cents(value)
                totals['filled_orders_checked'] += 1
            final_cash = Decimal(200000)+sum((dec(r['cash_delta']) for r in detail['simulated_journal']),Decimal(0))
            assert cents(final_cash) == dec(result['end_cash_cny'])
            shares = {}
            for row in detail['simulated_journal']:
                if row['kind'] in ('buy','sell','MIXED_SHARE_CREDIT'):
                    symbol = row['symbol']; sign = -1 if row['kind']=='sell' else 1
                    shares[symbol] = shares.get(symbol,0)+sign*row['quantity']
                    assert shares[symbol]>=0
            assert sum(shares.values()) == result['end_physical_shares']
            if result['state']=='RESOLVED_RESET_SLEEVE_SIMULATION':
                assert not result['reasons'] and not result['uncertain_execution_inputs']
                assert result['first_interruption'] is None and not any(shares.values())
                assert all(c['active'] and c['paid'] and not c['remaining_qty'] and dec(c['locked_tax'])==dec(c['tax_paid']) for c in detail['claims'])
                assert all(r['state']=='KNOWN_DIAGNOSTIC' for r in detail['equity'])
                pnl = final_cash-Decimal(200000)
                assert dec(result['net_pnl_cny'])==pnl
                assert abs(result['net_return']-float(pnl/200000))<1e-15
                assert sum((dec(b['net_pnl_cny']) for b in detail['batches']),Decimal(0))==pnl
                assert result['sleeve_positive']==(pnl>0)
                totals['resolved_cash_and_batch_pnl_checks'] += 1
            else:
                assert result['reasons'] and result['net_return'] is None and result['net_pnl_cny'] is None
                totals['unresolved_returns_preserved'] += 1
    assert totals['case_records']==6030 and totals['immature_cases']==9 and totals['mature_cases']==6021
    frame = pd.DataFrame(cases)
    for report in summary['comparisons']:
        group = frame[frame.slippage_bps.eq(report['slippage_bps'])]
        panel = group.pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models'])
        common = panel.dropna()
        assert report['scheduled_cohorts']==len(panel)==670
        assert report['common_resolved_cohorts']==len(common)
        for model in spec['models']:
            assert abs(report['conditional_mean_net_returns'][model]-float(common[model].mean()))<1e-15
            assert report['conditional_positive_sleeve_frequencies'][model]==float(common[model].gt(0).mean())
        for key,value in report['conditional_mean_paired_differences'].items():
            a,b = key.split('__minus__')
            assert abs(value-float((common[a]-common[b]).mean()))<1e-15
        assert report['full_period_mean_net_returns'] is None and report['qualified_win_rate'] is None
    output = dict(status='PASS_ALL_CASE_IDENTITIES_RAW_PRICES_COSTS_CASH_AND_MISSINGNESS',
                  verified_at=datetime.now(timezone.utc).isoformat(),totals=totals,
                  summary_sha256=sha(public/'summary.json'),auditor_sha256=sha(Path(__file__)),
                  imported_new_executor=False,old_account_replays_rerun=0,external_http_requests=0,
                  independent_account_reconstruction=True,historical_PIT_recertified=False,
                  qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False)
    write_json(public/'verification.json',output)
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':
    verify(sys.argv[1])
