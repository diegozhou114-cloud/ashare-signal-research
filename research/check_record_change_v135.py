"""Independent date-close and source-bound no-fill classification checks."""
from copy import deepcopy
from decimal import Decimal as D

from verify_record_replay_v117a import possible_proof, qty_at
from verify_rights_replay_v113 import stable_rows
from verify_pause_rebinding_v130 import explanation


def check_change(record, old, events, cutoff, buys, sells, interval, pauses, previous):
    detail, result = record['replay_detail'], record['result']
    assert detail['candidates'] == old['candidates']
    for field in ('orders', 'equity'):
        assert stable_rows([r for r in old[field] if r['date'] < cutoff]) == stable_rows(
            [r for r in detail[field] if r['date'] < cutoff])
    assert stable_rows([r for r in old['orders'] if r['date'] <= cutoff]) == stable_rows(
        [r for r in detail['orders'] if r['date'] <= cutoff])
    assert [j for j in old['simulated_journal'] if j['date'] < cutoff] == [
        j for j in detail['simulated_journal'] if j['date'] < cutoff]

    expected = deepcopy(detail['result'])
    proofs = dict(buy=[], sell=[], interval=[], inherited=[])
    remaining = []
    for u in expected['unknown_execution_inputs']:
        if possible_proof(detail, u, 'buy', buys):
            fact = next(f for f in buys if (f['symbol'], f['exact_opening_date']) == (u['symbol'], u['date']))
            proofs['buy'].append(dict(**u, fact_id=fact['fact_id'],
                claim='REVIEWED_ORIGINAL_REJECTED_BUY_NO_NEW_FILL_OR_CASH_REALLOCATION'))
        elif possible_proof(detail, u, 'sell', sells):
            fact = next(f for f in sells if (f['symbol'], f['exact_opening_date']) == (u['symbol'], u['date']))
            proofs['sell'].append(dict(**u, checked_suspended_date=u['date'], fact_id=fact['fact_id'],
                claim='REVIEWED_ORIGINAL_REJECTED_SELL_NO_NEW_FILL_OR_QUOTE'))
        elif possible_proof(detail, u, 'sell', [], interval):
            proofs['interval'].append(dict(**u, fact_id=interval['fact_id'],
                scope='EXACT_ZERO_FILL_SELL_INSIDE_REVIEWED_INTERVAL'))
        else:
            remaining.append(u)
    for side, facts in [('buy', buys), ('sell', sells)]:
        order = {f['fact_id']: i for i, f in enumerate(facts)}
        proofs[side].sort(key=lambda p: order[p['fact_id']])
    final_remaining = []
    for unknown in remaining:
        proof = explanation(unknown, detail, pauses, previous)
        if proof:
            proofs['inherited'].append(proof)
        else:
            final_remaining.append(unknown)
    remaining = final_remaining
    assert record['freshly_checked_opening_explanations'] == proofs
    expected['unknown_execution_inputs'] = remaining
    if not remaining:
        expected['reasons'] = [r for r in expected['reasons'] if r != 'EXECUTION_INPUT_UNRESOLVED']
    if not expected['reasons'] and all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity']):
        pnl = D(expected['end_cash_cny']) - 200000
        expected.update(state='RESOLVED_V135_PRIMARY_DATE_OVERLAY', net_pnl_cny=str(pnl),
            net_return=float(pnl / 200000), sleeve_positive=pnl > 0)
    assert result == expected

    # An owned repaired entitlement must stop at its actual record close while
    # its cash/share/tax/credit terms remain unknown. Ex-date is not that clock.
    owned = [e for e in events if result['signal_date'] <= e['record_date'] <= result['end_date']
             and qty_at(detail, e['symbol'], e['record_date']) > 0]
    if owned:
        first = min(e['record_date'] for e in owned)
        stop = result['first_interruption']
        matches = [e for e in owned if (e['symbol'], e['record_date'], e['ex_date']) ==
                   (stop.get('symbol'), stop.get('record_date'), stop.get('ex_date'))]
        assert matches and stop['reason'] == 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE'
        assert stop['clock'] == 'RECORD_CLOSE' and stop['date'] == first
        assert result['net_return'] is None
    assert result['actual_broker_reconciled'] is False
