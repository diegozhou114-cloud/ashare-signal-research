"""Independent exact-rejection audit and full current gap inventory; no executors."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def read(p): return json.loads((ROOT / p).read_text())
def sha(p): return hashlib.sha256((ROOT / p).read_bytes()).hexdigest()


def applies(detail, u, fact):
    if u['reason'] != 'MISSING_CURRENT_BAR' or u['symbol'] != fact['symbol']:
        return False
    if not fact['start_date'] <= u['date'] < fact['end_date']: return False
    rows = [o for o in detail['orders'] if o['symbol'] == u['symbol'] and o['date'] == u['date'] and o['side'] == 'sell']
    return (len(rows) == 1 and rows[0]['status'] == 'BLOCKED' and rows[0]['filled_qty'] == 0
            and rows[0]['reason'] == u['reason'] and
            all(rows[0].get(k) is None for k in ('price','notional','fees','cash_after')))


def run(protocol):
    spec = read(protocol)
    for p,s in spec['frozen_sha256'].items(): assert sha(p) == s, p
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    public = ROOT / spec['report_directory']
    assert not (public / 'verification.json').exists()
    summary = read(spec['report_directory'] + '/summary.json')
    assert summary['protocol_sha256'] == sha(protocol)
    for p,s in summary['output_sha256'].items(): assert sha(p) == s,p
    source = read(spec['source_audit'])
    assert source['status'] == 'PASS_V114A_OPEN_START_AND_EXCLUSIVE_RESUMPTION_ORIGINAL_PDFS'
    fact = source['fact']
    assert fact['start_precision'] == 'OPEN' and fact['end_kind'] == 'RESUMPTION_EXCLUSIVE'
    replacements = {}
    with gzip.open(ROOT / spec['rights_cases'], 'rt') as rows:
        for line in rows:
            r = json.loads(line)
            replacements[tuple(r['result'][k] for k in ('signal_date','model','slippage_bps'))] = (r['replay_detail'], hashlib.sha256(line.encode()).hexdigest())
    parents = read(spec['parent_results'])
    gaps, results, negatives, count, prior_preserved = [], [], [], 0, 0
    with gzip.open(ROOT / spec['original_cases'], 'rt') as original, gzip.open(ROOT / spec['data_directory'] / 'classifications.jsonl.gz','rt') as classified:
        for old_line, parent, current_line in zip(original, parents, classified, strict=True):
            old, current = json.loads(old_line), json.loads(current_line)
            key = tuple(parent[k] for k in ('signal_date','model','slippage_bps'))
            assert key == tuple(old['result'][k] for k in ('signal_date','model','slippage_bps'))
            detail, economic_sha = replacements.get(key, (old, hashlib.sha256(old_line.encode()).hexdigest()))
            assert current['economic_source_kind'] == ('v113' if key in replacements else 'v95a')
            assert current['economic_case_line_sha256'] == economic_sha
            digest = hashlib.sha256(json.dumps(parent, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
            assert digest == current['parent_result_sha256']
            assert current['execution_replayed'] is False and current['original_economic_trace_unchanged'] is True
            proofs, remaining = [], []
            for unknown in parent.get('unknown_execution_inputs', []):
                if applies(detail, unknown, fact):
                    proofs.append(dict(**unknown, fact_id=fact['fact_id'], scope='EXACT_ZERO_FILL_SELL_INSIDE_REVIEWED_INTERVAL'))
                    if not negatives:
                        for kind in ('previous_session','resumption_date','filled_qty','price','buy_side'):
                            changed, u = deepcopy(detail), dict(unknown)
                            if kind == 'previous_session': u['reason'] = 'MISSING_PREVIOUS_SESSION'
                            elif kind == 'resumption_date': u['date'] = fact['end_date']
                            else:
                                o = next(o for o in changed['orders'] if (o['symbol'],o['date'],o['side']) == (u['symbol'],u['date'],'sell'))
                                if kind == 'filled_qty': o['filled_qty'] = 100
                                elif kind == 'price': o['price'] = '1.00'
                                else: o['side'] = 'buy'
                            assert not applies(changed, u, fact), kind
                            negatives.append(kind)
                else: remaining.append(unknown)
            result = current['result']
            expected = deepcopy(parent)
            if proofs:
                expected['unknown_execution_inputs'] = remaining
                if not remaining:
                    expected['reasons'] = [r for r in expected['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
                # This source cannot resolve a remaining previous-session requirement.
                resolved = not expected['reasons'] and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity'])
                if resolved:
                    cash = D(200000) + sum((D(j['cash_delta']) for j in detail['simulated_journal']), D(0))
                    assert cash == D(parent['end_cash_cny'])
                    assert not parent['end_physical_shares'] and parent['first_interruption'] is None
                    assert all(c['active'] and c['paid'] and not c['remaining_qty'] and D(c['locked_tax']) == D(c['tax_paid']) for c in detail['claims'])
                    pnl = cash - 200000
                    assert sum((D(b['net_pnl_cny']) for b in detail['batches']), D(0)) == pnl
                    expected.update(state='RESOLVED_V115_AUDITED_INTERVAL_NO_SALE', net_pnl_cny=str(pnl), net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
            assert result == expected and current['no_sale_explanations'] == proofs
            count += len(proofs)
            if parent['net_return'] is not None:
                assert result == parent; prior_preserved += 1
            results.append(result)
            ident = dict(signal_date=key[0], model=key[1], slippage_bps=key[2])
            gaps.extend([dict(**ident, stage='SOURCE_INPUT', **u) for u in result.get('unknown_execution_inputs',[])])
            if result.get('first_interruption'):
                s = result['first_interruption']
                gaps.append(dict(**ident,stage='ACCOUNT_INTERRUPTION',date=s['date'],symbol=s.get('symbol',''),reason=s['reason']))
            for lot in detail.get('physical_lots',[]):
                if lot['quantity']:
                    gaps.append(dict(**ident,stage='UNSOLD_POSITION',date=result['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or D(c['locked_tax']) != D(c['tax_paid']) for c in detail.get('claims',[])):
                gaps.append(dict(**ident,stage='UNSETTLED_RIGHT_OR_TAX',date=result['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
    assert len(results) == summary['case_records'] == 6030 and len(negatives) == 5
    assert count == summary['explained_inputs']
    totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else 'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved'] == summary['resolved_cases']
    assert summary['newly_resolved_cases'] == totals['resolved'] - prior_preserved
    assert summary['source_audit_sha256'] == sha(spec['source_audit'])
    for field in ('new_account_replays','new_fills','new_http_requests','new_model_fits','new_unseen_return_samples'):
        assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_promoted'] is False
    # Reconstruct all conditional comparisons without importing the producer.
    frame = pd.DataFrame(results)
    models = spec['models']
    assert len(summary['comparisons']) == len(spec['cost_scenarios_bps'])
    for bps, comparison in zip(spec['cost_scenarios_bps'], summary['comparisons'], strict=True):
        values = frame[frame.slippage_bps.eq(bps)].pivot(index='signal_date', columns='model', values='net_return').reindex(columns=models)
        common = values.dropna()
        expected = dict(slippage_bps=bps, scheduled_cohorts=len(values), common_resolved_cohorts=len(common),
            unresolved_or_immature_cohorts=len(values)-len(common), complete_case_means_are_conditional_not_full_period=True,
            conditional_mean_net_returns={m:float(common[m].mean()) if len(common) else None for m in models},
            conditional_positive_sleeve_frequencies={m:float(common[m].gt(0).mean()) if len(common) else None for m in models},
            conditional_mean_paired_differences={a+'__minus__'+b:float((common[a]-common[b]).mean()) if len(common) else None
                for a,b in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]},
            full_period_mean_net_returns=None, continuous_account_return=None, statistical_significance=None, qualified_win_rate=None)
        assert comparison == expected
    table = pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps'])
    table.to_csv(public / 'ordered_gap_queue.csv',index=False,mode='x')
    primary = table[table.slippage_bps.eq(10)]
    queues = {}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part = primary[primary.stage.eq(stage)]
        grouped = part.groupby(['date','symbol','reason']).agg(affected_case_rows=('model','size'), signal_dates=('signal_date', lambda x:'|'.join(sorted(set(x)))), models=('model', lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(public / name,index=False,mode='x')
        queues[stage] = dict(primary_rows=len(part),unique_date_symbol_reason=len(grouped))
    output_files = ['ordered_gap_queue.csv','source_input_queue.csv','interruption_queue.csv']
    report = dict(status='PASS_V115_6030_CLASSIFICATIONS_NO_NEW_FILL_OR_PREVIOUS_SESSION_EXEMPTION',
        verified_at=datetime.now(timezone.utc).isoformat(),auditor_sha256=sha('research/verify_exit_classifications_v115.py'),
        protocol_sha256=sha(protocol),totals=dict(totals),explained_inputs=count,prior_resolved_preserved=prior_preserved,
        primary_gap_stage_counts=primary.stage.value_counts().to_dict(),primary_queues=queues,
        negative_controls_passed=negatives,imports_classifier_or_executor=False,new_replays=0,new_model_fits=0,
        conditional_comparisons_independently_verified=True,
        new_http_requests=0,new_unseen_return_samples=0,qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={name:sha(public / name) for name in output_files})
    with (public / 'verification.json').open('x') as out:
        json.dump(report,out,ensure_ascii=False,indent=2,allow_nan=False);out.write('\n')
    print(json.dumps({k:v for k,v in report.items() if k!='output_sha256'},ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
