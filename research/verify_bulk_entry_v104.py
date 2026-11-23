"""Independent multi-fact rejection and sealed cash audit; no executor imports."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MODELS = ['asr', 'ridge', 'asr_ranker_v58']


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def dec(value):
    return Decimal(str(value))


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def eligible(detail, unknown, facts):
    symbol, day = unknown['symbol'], unknown['date']
    if (symbol, day) not in facts or unknown['reason'] not in {'ENTRY_BAR_MISSING', 'MISSING_CURRENT_BAR'}:
        return False
    orders = [o for o in detail['orders'] if o['symbol'] == symbol and o['date'] == day and o['side'] == 'buy']
    candidates = [c for c in detail['candidates'] if c['symbol'] == symbol and c['entry_date'] == day]
    if len(orders) != 1 or len(candidates) != 1:
        return False
    order, candidate = orders[0], candidates[0]
    return (order['filled_qty'] == 0 and order['status'] == 'BLOCKED' and
        order['reason'] == candidate['status'] == 'MISSING_CURRENT_BAR' and candidate['batch_id'] is None and
        all(order[k] is None for k in ['batch_id', 'price', 'notional', 'fees', 'cash_after']) and
        not any(b['symbol'] == symbol for b in detail['batches']))


def verify(protocol, audit_protocol):
    spec, contract = read(protocol), read(audit_protocol)
    for p, h in {**spec['frozen_sha256'], **contract['frozen_sha256']}.items():
        assert sha(p) == h, p
    assert {n: version(n) for n in spec['versions']} == spec['versions']
    for p in [protocol, audit_protocol, contract['auditor']]:
        assert subprocess.check_output(['git', 'show', 'HEAD:' + p], cwd=ROOT) == (ROOT / p).read_bytes()
    public, data = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    for name in ['verification.json', 'ordered_gap_queue.csv', 'new_no_buy_explanations.csv', 'coverage_by_year.csv']:
        assert not (public / name).exists()
    source = read(spec['source_verification'])
    assert source['status'] == 'PASS_ALL_37_PRIMARY_SOURCE_ASSOCIATIONS_AND_28_EXACT_OPENING_FACTS'
    assert source['imports_producer_classifier_or_executor'] is False and source['new_classifications'] == 0
    assert source['audited_opening_facts_sha256'] == sha(spec['audited_facts'])
    facts_list = read(spec['audited_facts'])
    assert facts_list == read(str((data / 'validated_facts.json').relative_to(ROOT)))
    facts = {(f['symbol'], f['exact_opening_date']): f for f in facts_list}
    assert len(facts) == len(facts_list) == 28
    for f in facts_list:
        assert f['retrospective_only'] is True and f['independent_source_audit_required'] is False
        assert f['original_signal_pit_available'] is f['actual_broker_or_full_PIT_certified'] is False
    fact_order = {f['fact_id']: i for i, f in enumerate(facts_list)}
    summary, published = read(spec['report_directory'] + '/summary.json'), read(spec['report_directory'] + '/case_results.json')
    assert summary['protocol_sha256'] == sha(protocol)
    assert summary['source_verification_sha256'] == sha(spec['source_verification'])
    assert subprocess.check_output(['git', 'show', summary['registration_commit'] + ':' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in summary['output_sha256'].items():
        assert sha(p) == h, p
    totals, results, gaps, proof_rows, changed = Counter(), [], [], [], []
    variable = {'unknown_execution_inputs', 'reasons', 'state', 'net_return', 'net_pnl_cny', 'sleeve_positive'}
    negative_controls = []
    with (gzip.open(ROOT / spec['v95a_cases'], 'rt') as original,
          gzip.open(ROOT / spec['parent_classifications'], 'rt') as parent,
          gzip.open(data / 'classifications.jsonl.gz', 'rt') as current):
        for line in original:
            detail, parent_line = json.loads(line), next(parent)
            prior, new = json.loads(parent_line), json.loads(next(current))
            assert prior['source_case_line_sha256'] == new['source_case_line_sha256'] == hashlib.sha256(line.encode()).hexdigest()
            assert new['parent_classification_line_sha256'] == hashlib.sha256(parent_line.encode()).hexdigest()
            assert new['execution_replayed'] is False and new['original_economic_trace_unchanged'] is True
            old, result = prior['result'], new['result']
            identity = {k: result[k] for k in ['signal_date', 'model', 'slippage_bps']}
            assert set(result) == set(old)
            assert all(result[k] == v == detail['result'][k] for k, v in old.items() if k not in variable)
            totals['cases'] += 1
            results.append(result)
            immature = old['state'] == 'IMMATURE_H5_AT_FROZEN_END'
            totals['immature' if immature else 'mature'] += 1
            if immature:
                assert result == old and new['new_no_buy_explanations'] == []
                continue
            explained, remaining = [], []
            for u in old['unknown_execution_inputs']:
                if eligible(detail, u, facts):
                    f = facts[(u['symbol'], u['date'])]
                    explained.append(dict(symbol=u['symbol'], date=u['date'], reason=u['reason'], fact_id=f['fact_id'],
                        claim='REVIEWED_ORIGINAL_REJECTED_BUY_NO_NEW_FILL_OR_CASH_REALLOCATION'))
                    if not negative_controls:
                        for field, value in [('filled_qty', 100), ('price', '1.00'), ('cash_after', '200000.00')]:
                            test = deepcopy(detail)
                            order = next(o for o in test['orders'] if o['symbol'] == u['symbol'] and o['date'] == u['date'] and o['side'] == 'buy')
                            order[field] = value
                            assert not eligible(test, u, facts)
                            negative_controls.append(field)
                else:
                    remaining.append(u)
            explained.sort(key=lambda p: fact_order[p['fact_id']])
            assert explained == new['new_no_buy_explanations'] and remaining == result['unknown_execution_inputs']
            reasons = [r for r in old['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED' or remaining]
            assert result['reasons'] == reasons
            resolved = not reasons and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity'])
            totals['reclassified_unknown_inputs'] += len(explained)
            if old['net_return'] is not None:
                assert resolved and result == old
                totals['original_resolved_preserved'] += 1
            elif resolved:
                assert not old['end_physical_shares'] and old['first_interruption'] is None
                assert not any(l['quantity'] for l in detail['physical_lots'])
                assert all(c['active'] and c['paid'] and not c['remaining_qty'] and dec(c['locked_tax']) == dec(c['tax_paid']) for c in detail['claims'])
                cash = Decimal(200000) + sum((dec(j['cash_delta']) for j in detail['simulated_journal']), Decimal(0))
                assert cash == dec(old['end_cash_cny']) == dec(detail['equity'][-1]['cash'])
                pnl = cash - 200000
                assert sum((dec(b['net_pnl_cny']) for b in detail['batches']), Decimal(0)) == pnl
                assert result['state'] == 'RESOLVED_V104_BULK_ORIGINAL_REJECTED_BUYS'
                assert dec(result['net_pnl_cny']) == pnl and result['net_return'] == float(pnl / 200000)
                assert result['sleeve_positive'] == (pnl > 0)
                totals['newly_resolved'] += 1
                changed.append(identity)
            else:
                assert result['state'] == old['state'] and result['net_return'] is result['net_pnl_cny'] is result['sleeve_positive'] is None
            totals['resolved' if resolved else 'unresolved_mature'] += 1
            proof_rows.extend([{**identity, **p} for p in explained])
            gaps.extend([dict(**identity, stage='SOURCE_INPUT', **u) for u in remaining])
            if result['first_interruption']:
                u = result['first_interruption']
                gaps.append(dict(**identity, stage='ACCOUNT_INTERRUPTION', date=u['date'], symbol=u.get('symbol', ''), reason=u['reason']))
            for lot in detail['physical_lots']:
                if lot['quantity']:
                    gaps.append(dict(**identity, stage='UNSOLD_POSITION', date=result['end_date'], symbol=lot['symbol'], reason='POSITION_RETAINED', quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or dec(c['locked_tax']) != dec(c['tax_paid']) for c in detail['claims']):
                gaps.append(dict(**identity, stage='UNSETTLED_RIGHT_OR_TAX', date=result['end_date'], symbol='', reason='KNOWN_CLAIM_OPEN'))
            if totals['cases'] % 1200 == 0:
                print(dict(cases=totals['cases']), flush=True)
        assert next(parent, None) is next(current, None) is None
    assert results == published and totals['cases'] == summary['case_records'] == 6030
    assert totals['mature'] == 6021 and totals['immature'] == 9
    assert totals['newly_resolved'] == summary['newly_resolved_cases']
    assert totals['reclassified_unknown_inputs'] == summary['reclassified_unknown_inputs']
    assert len(negative_controls) == 3
    frame, years = pd.DataFrame(results), []
    assert [c['slippage_bps'] for c in summary['comparisons']] == [5, 10, 20]
    for c in summary['comparisons']:
        panel = frame[frame.slippage_bps.eq(c['slippage_bps'])].pivot(index='signal_date', columns='model', values='net_return').reindex(columns=MODELS)
        common = panel.dropna()
        assert len(panel) == c['scheduled_cohorts'] == 670 and len(common) == c['common_resolved_cohorts']
        assert c['unresolved_or_immature_cohorts'] == 670 - len(common)
        assert c['complete_case_means_are_conditional_not_full_period'] is True
        for model in MODELS:
            assert abs(c['conditional_mean_net_returns'][model] - common[model].mean()) < 1e-15
            assert c['conditional_positive_sleeve_frequencies'][model] == common[model].gt(0).mean()
        for key, value in c['conditional_mean_paired_differences'].items():
            a, b = key.split('__minus__')
            assert abs(value - (common[a] - common[b]).mean()) < 1e-15
        for key in ['full_period_mean_net_returns', 'continuous_account_return', 'statistical_significance', 'qualified_win_rate']:
            assert c[key] is None
        for year, group in panel.groupby(panel.index.str[:4]):
            years.append(dict(year=year, slippage_bps=c['slippage_bps'], scheduled=len(group), common_resolved=len(group.dropna())))
    for key in ['new_http_requests', 'account_replays', 'new_fills', 'new_model_fits', 'unseen_return_samples']:
        assert summary[key] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None and summary['model_promoted'] is False
    outputs = ['ordered_gap_queue.csv', 'new_no_buy_explanations.csv', 'coverage_by_year.csv']
    for name, rows in zip(outputs, [gaps, proof_rows, years]):
        table = pd.DataFrame(rows)
        if 'date' in table:
            table = table.sort_values(['date', 'signal_date', 'symbol', 'model', 'slippage_bps'])
        table.to_csv(public / name, index=False, mode='x')
    receipt = dict(status='PASS_28_AUDITED_OPENING_FACTS_ORIGINAL_REJECTED_BUYS_AND_6030_ECONOMIC_TRACES',
        verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha(contract['auditor']),
        audit_protocol_sha256=sha(audit_protocol), protocol_sha256=sha(protocol), summary_sha256=sha(spec['report_directory'] + '/summary.json'),
        totals=dict(totals), audited_source_receipt_sha256=sha(spec['source_verification']),
        negative_economic_controls_passed=negative_controls, imports_classifier_or_executor=False,
        new_http_requests=0, account_replays=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, changed_case_identities=changed, output_sha256={name: sha(spec['report_directory'] + '/' + name) for name in outputs})
    write(public / 'verification.json', receipt)
    print(json.dumps({k: v for k, v in receipt.items() if k not in {'changed_case_identities', 'output_sha256'}}, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Economic audit is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        verify(*sys.argv[1:])
