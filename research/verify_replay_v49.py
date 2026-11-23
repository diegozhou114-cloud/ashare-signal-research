"""Separate CSV/Decimal reconstruction; imports no execution or tax ledger code."""
import ast
import calendar
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal as D, ROUND_HALF_UP
import hashlib
import json
from pathlib import Path
import subprocess
import time

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v49'
DATA = ROOT/'data_research/asr_v49'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def saved(path):
    return json.loads((ROOT/path).read_text())


def cents(value):
    return D(str(value)).quantize(D('.01'), rounding=ROUND_HALF_UP)


def rate(e, acquired, day):
    a, b = date.fromisoformat(acquired), date.fromisoformat(day)
    y, m = a.year+(a.month == 12), a.month%12+1
    month = date(y, m, min(a.day, calendar.monthrange(y, m)[1]))
    year = date(a.year+1, a.month, min(a.day, calendar.monthrange(a.year+1, a.month)[1]))
    legacy = e['record_date'] < '2015-09-08'
    return (D('.20') if b <= month else D('.10') if b <= year else D('.05') if legacy else D(0))-(D('.05') if legacy else D(0))


def supplement(c, lots, day, qty):
    if not qty:
        return D(0)
    e, acquired = c['event'], lots[c['lot_id']]['acquired']
    assert acquired is not None
    if e.get('literal_mixed_coefficients'):
        assert rate(e, acquired, day) == D('.15')
        return cents(D(e['announced_short_supplement_per_old_share'])*qty)
    return cents(D(e['cash_per_share'])*qty*rate(e, acquired, day))


def fee(day, side, gross):
    return max(D(5),cents(gross*D('.0003')))+cents(gross*D('.00001' if day >= '2022-04-29' else '.00002'))+(cents(gross*D('.0005' if day >= '2023-08-28' else '.001')) if side == 'sell' else D(0))


def quantities(lots):
    result = defaultdict(int)
    for l in lots:
        result[l['symbol']] += l['quantity']
    return {s:q for s,q in result.items() if q}


def verify():
    started = time.monotonic()
    s = saved('reports_v3/asr_v49/summary.json')
    for group in ['implementation_sha256','output_sha256']:
        for p,h in s[group].items():assert sha(ROOT/p)==h,p
    name='research/asr_v49_replay_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',s['replay_plan_commit']+':'+name],cwd=ROOT)
    for p,h in saved(name)['input_sha256'].items():assert sha(ROOT/p)==h,p
    for v in range(35,49):
        for p,h in saved(f'reports_v3/asr_v{v}/summary.json')['output_sha256'].items():assert sha(ROOT/p)==h,p
    old=saved('data_research/asr_v35/old_output_hashes.json')
    for p,h in old.items():assert sha(p)==h,p
    weights=saved('reports_v3/asr_v8/summary.json')['model_folds']
    for r in weights:assert sha(ROOT/r['file'])==r['sha256']
    assert sha(ROOT/'models_v3/bundle.joblib')=='a4da94dfb2471fee6c15a5373a7dc9edac56a9d67b4482b0b2c1567d868a9d37'
    before=pd.read_csv(ROOT/'reports_v3/asr_v47/event_readiness.csv')
    after=pd.read_csv(PUB/'event_readiness.csv')
    changed=after.primary_date_source_v49.notna()
    assert len(after)==30414 and changed.sum()==1
    assert after.loc[changed,'symbol'].tolist()==['sz002500']
    assert after.loc[changed,'ex_date'].tolist()==['2013-06-17']
    assert after.loc[changed,'record_date'].tolist()==['2013-06-14']
    assert after.loc[changed,'record_date_primary_verified'].eq(True).all()
    assert not before.loc[changed,'record_date_primary_verified'].eq(True).any()
    for col in before:
        a,b=(before.loc[~changed,col],after.loc[~changed,col]) if col in ['record_date','record_date_primary_verified'] else (before[col],after[col])
        pd.testing.assert_series_equal(a,b,check_exact=True)
    assert saved('reports_v3/asr_v49/source_verification.json')['status']=='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    assert not saved('reports_v3/asr_v49/source_review.json')['new_settlement_candidates']
    protocol=saved('research/asr_v48_next_step_protocol.json')
    expected={(a['account'],q) for a in protocol['scope']['accounts'] for q in a['conservative_integer_alternatives']}
    conditional=[a for a in s['accounts'] if a.get('allocation_case')]
    assert {(a['base_account'],a['allocation_case']['transfer_qty']) for a in conditional}==expected
    assert len(s['accounts'])==18 and len(conditional)==6
    assert all(s[k] is None for k in ['probabilities','weighted_result','global_return_bounds','whole_history_net_metrics','qualified_win_rate'])
    target_id='v46_sz002385_2013-05-28'
    sessions = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date
    dates = sessions[sessions.between('2013-01-04','2026-10-23')].tolist()
    score = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    sources = {r['symbol']:r['bars'] for r in saved('data_research/asr_v8/manifest.json')['results'] if r['ok']}
    cache = {}

    def bars(symbol):
        if symbol not in cache:
            r = sources[symbol]
            p = ROOT/'data_research/asr_v8'/r['file']
            assert sha(p) == r['sha256']
            cache[symbol] = pd.read_parquet(p).set_index('date')
        return cache[symbol]

    def mark(symbol, day, side):
        f, d = bars(symbol), pd.Timestamp(day)
        history = f.loc[:d]
        assert len(history)
        return D(str(history.iloc[-1]['raw_'+side] if history.index[-1] == d else history.iloc[-1]['raw_close']))

    events = saved('data_research/asr_v35/cash_events.json')+saved('data_research/asr_v47/added_events.json')
    totals = dict(known_days=0, fills=0, candidates=0, claims=0, paid_claims=0, mixed_credits=0,tax_disposals=0,tax_debits=0,tax_paid_cny=D(0))
    results = []
    for result in s['accounts']:
        account, strategy = result['account'], result['strategy']
        equity, orders, batches, candidates = [pd.read_csv(DATA/f'{account}__{k}.csv',dtype=str).fillna('') for k in ['equity','orders','batches','candidates']]
        ledger = saved(f'data_research/asr_v49/{account}__ledger.json')
        assumption = result.get('allocation_case')
        if assumption:
            registered = next(a for a in protocol['scope']['accounts'] if a['account'] == result['base_account'])
            assert assumption['original_qty'] == registered['observed_partial_session_old_shares']
            assert assumption['transfer_qty'] in registered['conservative_integer_alternatives']
            assert assumption['protocol_sha256'] == sha(ROOT/'research/asr_v48_next_step_protocol.json')
            target_event = next(e for e in events if e['event_id'] == target_id)
            assert all(assumption[k] == target_event[k] for k in ['primary_sha256','source_review_sha256'])
            assert target_event['transfer_per_share'] == '0.9989711' and target_event['bonus_per_share'] == '0'
            assert ledger['allocation_case'] == assumption and ledger['scenario_conditioned']
        version=48 if assumption else 47
        prior = saved(f"data_research/asr_v{version}/{account}__ledger.json")
        for key in ['journal','tax_disposals']:assert ledger[key][:len(prior[key])] == prior[key]
        for claim in prior['claims']:
            matched = [c for c in ledger['claims'] if (c['event']['event_id'],c['lot_id']) == (claim['event']['event_id'],claim['lot_id'])]
            assert len(matched) == 1
            assert all(matched[0][k] == claim[k] for k in ['event','lot_id','original_qty','gross','upfront_tax','net_cash','economic_batch_id'])
        assert equity.date.tolist() == dates
        wanted = score[score.date.isin(pd.to_datetime(dates[::5])) & score[strategy].notna()]
        wanted = wanted.sort_values(['date',strategy,'symbol'],ascending=[True,False,True]).groupby('date').head(20)
        actual = candidates.sort_values(['signal_date','rank'],key=lambda c:pd.to_numeric(c) if c.name=='rank' else c)
        assert list(zip(actual.signal_date,actual.symbol)) == [(str(r.date.date()),r.symbol) for r in wanted.itertuples()]
        assert not candidates.duplicated(['signal_date','symbol']).any()
        assert len(candidates) == result['candidate_rows'] == result['candidate_rows_preserved']
        interruption = result['first_interruption']
        suffix = equity[equity.date.ge(interruption['date'])]
        assert suffix.state.eq('UNRESOLVED').all()
        for col in ['cash','available_cash','nav_cny','stock_value','dividend_receivable','dividend_tax_reserve','physical_shares','tax_shares']:
            assert suffix[col].eq('').all()
        assert not orders.date.gt(interruption['date']).any()
        if interruption['clock'] == 'PRE_OPEN':
            assert not orders.date.eq(interruption['date']).any()
        cash, physical, tax, claims = D(200000), [], [], []
        by_day, journal = defaultdict(list), defaultdict(list)
        costs, sales, active = defaultdict(lambda:D(0)), defaultdict(lambda:D(0)), {}
        count, credits, disposals, debits = 0, [], [], []
        for r in orders.to_dict('records'):
            by_day[r['date']].append(r)
        for r in ledger['journal']:
            assert 'receipt_id' not in r
            journal[r['date']].append(r)

        def reserve(day):
            return sum((supplement(c,tax,day,c['remaining_qty'])+c['locked_tax']-c['tax_paid'] for c in claims if c['active']), D(0))

        for row in equity.to_dict('records'):
            day = row['date']
            known = row['state'] == 'KNOWN_DIAGNOSTIC'
            if not known and not (day == interruption['date'] and interruption['clock'] == 'RECORD_CLOSE'):
                continue
            start_cash = cash
            for c in claims:
                if day >= c['event']['ex_date']:
                    c['active'] = True
                e = c['event']
                if e.get('literal_mixed_coefficients') and day == e['credit_date']:
                    bonus, transfer = D(e['bonus_per_share'])*c['original_qty'], D(e['transfer_per_share'])*c['original_qty']
                    if e['event_id'] == target_id and assumption:
                        assert c['original_qty'] == assumption['original_qty']
                        assert e == target_event
                        transfer = D(assumption['transfer_qty'])
                        recorded = [r for r in journal[day] if r['kind'] == 'MIXED_SHARE_CREDIT' and r['event_id'] == target_id]
                        assert len(recorded) == 1 and recorded[0]['allocation_assumption'] == assumption
                        assert recorded[0]['theoretical_transfer_qty'] == str(D('0.9989711')*c['original_qty'])
                        assert recorded[0]['literal_transfer_per_share'] == '0.9989711' and not recorded[0]['actual_allocation_verified']
                    assert int(bonus) == bonus and int(transfer) == transfer
                    qty = int(bonus+transfer)
                    physical.append(dict(symbol=e['symbol'], acquired=day, quantity=qty, listing=e['first_trading_date']))
                    tax.append(dict(id=len(tax),symbol=e['symbol'],acquired=None,quantity=qty,tax_age_unknown=True))
                    credits.append(dict(date=day,symbol=e['symbol'],bonus_qty=int(bonus),transfer_qty=int(transfer),quantity=qty))
            opening = quantities(physical)
            target, used = None, defaultdict(lambda:D(0))
            for order in by_day[day]:
                q = int(order['filled_qty'])
                if not q:
                    continue
                symbol, side = order['symbol'], order['side']
                raw, price = mark(symbol,day,'open'), D(order['price'])
                assert price == raw*(1+(1 if side=='buy' else -1)*D(result['slippage_bps'])/10000)
                charge = fee(day,side,price*q)
                assert D(order['fees']) == charge and D(order['notional']) == cents(price*q)
                previous = dates[dates.index(day)-1]
                f = bars(symbol)
                assert pd.Timestamp(day) in f.index and pd.Timestamp(previous) in f.index
                assert not bool(f.at[pd.Timestamp(day),'is_suspended'])
                used[symbol] += raw*q
                assert used[symbol] <= D(str(f.at[pd.Timestamp(previous),'amount']))*D('.01')
                if side == 'buy':
                    if target is None:
                        stock = sum((mark(z,day,'open')*n for z,n in quantities(physical).items()),D(0))
                        recv = sum((c['net_cash'] for c in claims if c['active'] and not c['paid']),D(0))
                        target = cents(max(D(0),cash+stock+recv-reserve(day))*D('.05'))
                    cost = cents(price*q+charge)
                    assert q%100 == 0 and cost <= target and cost <= max(D(0),cash-reserve(day))
                    assert len(quantities(physical)) < 20 and not quantities(physical).get(symbol,0)
                    physical.append(dict(symbol=symbol, acquired=day, quantity=q))
                    cash -= cost
                    costs[order['batch_id']] += cost
                    active[symbol] = order['batch_id']
                else:
                    total = quantities(physical).get(symbol,0)
                    assert q <= total and (q%100 == 0 or q==total)
                    left = q
                    for lot in physical:
                        if lot['symbol'] != symbol or (lot.get('listing',day+'z') > day if 'listing' in lot else lot['acquired'] >= day):
                            continue
                        take = min(left,lot['quantity']); lot['quantity'] -= take; left -= take
                        if not left:
                            break
                    assert left == 0
                    proceeds = cents(price*q-charge)
                    cash += proceeds
                    sales[order['batch_id']] += proceeds
                    if not quantities(physical).get(symbol,0):
                        active.pop(symbol,None)
                assert cash == D(order['cash_after']) >= 0
                count += 1
            if not known:
                assert cash == start_cash+sum((D(r['cash_delta']) for r in journal[day]),D(0))
                continue
            closing = quantities(physical)
            for symbol in sorted(set(opening)|set(closing)):
                net = closing.get(symbol,0)-opening.get(symbol,0)
                if net > 0:
                    tax.append(dict(id=len(tax),symbol=symbol,acquired=day,quantity=net))
                elif net < 0:
                    left = -net
                    for lot in tax:
                        if lot['symbol'] != symbol or not lot['quantity']:
                            continue
                        take = min(left,lot['quantity'])
                        for c in claims:
                            if c['lot_id'] == lot['id']:
                                qty = min(take,c['remaining_qty'])
                                amount = supplement(c,tax,day,qty)
                                c['locked_tax'] += amount
                                c['remaining_qty'] -= qty
                                if qty:
                                    info = dict(event_id=c['event']['event_id'], acquired=lot['acquired'], disposal=day,
                                        quantity=qty, tier='SHORT' if rate(c['event'],lot['acquired'],day)==D('.15') else 'MEDIUM' if rate(c['event'],lot['acquired'],day)==D('.05') else 'LONG',
                                        tax_reserve_locked_cny=str(amount),actual_broker_debit=False)
                                    if c['event'].get('literal_mixed_coefficients'):
                                        info['announced_supplement_per_old_share']=c['event']['announced_short_supplement_per_old_share']
                                    else:
                                        info['supplement_rate']=str(rate(c['event'],lot['acquired'],day))
                                    disposals.append(info)
                        lot['quantity'] -= take; left -= take
                        if not left:
                            break
                    assert not left
            assert quantities(tax) == closing
            for e in events:
                if e['record_date'] != day:
                    continue
                for lot in tax:
                    if lot['symbol'] != e['symbol'] or not lot['quantity']:
                        continue
                    assert lot['acquired'] is not None
                    qty = lot['quantity']; gross = cents(D(e['cash_per_share'])*qty)
                    upfront = (gross-cents(D(e['announced_net_cash_per_share'])*qty) if e.get('literal_mixed_coefficients') else
                        cents(D(e['cash_per_share'])*qty*D('.05')) if e['record_date']<'2015-09-08' else D(0))
                    claims.append(dict(event=e,lot_id=lot['id'],original_qty=qty,remaining_qty=qty,gross=gross,upfront_tax=upfront,
                        net_cash=gross-upfront,locked_tax=D(0),tax_paid=D(0),active=False,paid=False,economic_batch_id=active[e['symbol']]))
            for c in claims:
                if c['active'] and not c['paid'] and day >= c['event']['pay_date']:
                    cash += c['net_cash']; c['paid'] = True
            for c in claims:
                if c['active'] and c['paid']:
                    debit = min(cash,c['locked_tax']-c['tax_paid'])
                    c['tax_paid'] += debit; cash -= debit
                    if debit:
                        debits.append(dict(date=day,event_id=c['event']['event_id'],cash_delta=str(-debit)))
            stock = cents(sum((mark(z,day,'close')*n for z,n in closing.items()),D(0)))
            recv = sum((c['net_cash'] for c in claims if c['active'] and not c['paid']),D(0))
            liability = reserve(day)
            assert {z:q for z,q in ast.literal_eval(row['physical_shares']).items() if q} == closing
            assert {z:q for z,q in ast.literal_eval(row['tax_shares']).items() if q} == closing
            for key,value in dict(cash=cash,available_cash=max(D(0),cash-liability),stock_value=stock,
                dividend_receivable=recv,dividend_tax_reserve=liability,nav_cny=cents(cash+stock+recv-liability),
                zero_stock_recovery_stress_cny=cents(cash+recv-liability)).items():
                assert D(row[key]) == value, (account,day,key,row[key],str(value))
            assert cash == start_cash+sum((D(r['cash_delta']) for r in journal[day]),D(0))
            totals['known_days'] += 1
        assert cash == D(ledger['last_cash'])
        assert disposals == ledger['tax_disposals'], (account,'tax-disposals')
        actual_debits=[dict(date=r['date'],event_id=r['event_id'],cash_delta=r['cash_delta']) for r in ledger['journal'] if r['kind']=='SIMULATED_TAX_DEBIT']
        assert debits == actual_debits, (account,'simulated tax debits')
        assert len(claims) == len(ledger['claims'])
        for c,actual_claim in zip(claims,ledger['claims']):
            for key in ['original_qty','remaining_qty','lot_id','active','paid','economic_batch_id']:
                assert c[key] == actual_claim[key], (account,key)
            for key in ['gross','upfront_tax','net_cash','locked_tax','tax_paid']:
                assert c[key] == D(actual_claim[key]), (account,key)
        recorded_credits = [r for r in ledger['journal'] if r['kind']=='MIXED_SHARE_CREDIT']
        assert [{k:r[k] for k in credits[0]} for r in recorded_credits] == credits if credits else not recorded_credits
        resolved = []
        for b in batches.to_dict('records'):
            assert D(b['entry_cost']) == costs[b['batch_id']] and D(b['sale_proceeds']) == sales[b['batch_id']]
            if b['state']=='RESOLVED_CLOSED_PREFIX':
                owned = [c for c in claims if c['economic_batch_id']==b['batch_id']]
                pnl = cents(sales[b['batch_id']]-costs[b['batch_id']]+sum((c['net_cash']-c['locked_tax'] for c in owned),D(0)))
                assert D(b['net_pnl_cny']) == pnl and b['net_win']==str(pnl>0)
                resolved.append(pnl)
            else:
                assert b['net_pnl_cny'] == b['net_win'] == ''
        assert len(resolved)==result['financially_resolved_closed_prefix_batches']
        assert sum(p>0 for p in resolved)==result['prefix_net_wins']
        assert result['whole_history_win_rate'] is result['qualified_win_rate'] is None
        assert count==result['actual_fills']
        totals['fills'] += count; totals['candidates'] += len(candidates); totals['claims'] += len(claims)
        totals['paid_claims'] += sum(c['paid'] for c in claims); totals['mixed_credits'] += len(credits)
        totals['tax_disposals'] += len(disposals); totals['tax_debits'] += len(debits)
        totals['tax_paid_cny'] += sum((c['tax_paid'] for c in claims),D(0))
        results.append(dict(account=account,status='PASS',group='conditional' if assumption else 'deterministic',known_days=result['known_calendar_rows'],fills=count,candidates=len(candidates),claims=len(claims),paid_claims=sum(c['paid'] for c in claims),mixed_credits=len(credits),tax_disposals=len(disposals),simulated_tax_debits=len(debits),tax_paid_cny=str(sum((c['tax_paid'] for c in claims),D(0)))))
    totals['tax_paid_cny'] = str(totals['tax_paid_cny'])
    groups={}
    for group in ['deterministic','conditional']:
        rows=[r for r in results if r['group']==group]
        groups[group]={k:sum(r[k] for r in rows) for k in ['known_days','fills','candidates','claims','paid_claims','mixed_credits','tax_disposals','simulated_tax_debits']}
        groups[group].update(accounts=len(rows),full_calendar_rows=len(rows)*len(dates),tax_paid_cny=str(sum((D(r['tax_paid_cny']) for r in rows),D(0))))
    output=dict(status='PASS',audited_at=datetime.now(timezone.utc).isoformat(),
        auditor='Same agent, separate CSV/Decimal path; no execution or ledger imports; no external reviewer',
        accounts=results,groups=groups,copy_totals=totals,old_outputs_unchanged=len(old),
        historical_weights_unchanged=len(weights),bundle_unchanged=True,all_six_alternatives_retained=True,
        prior_claim_static_terms_and_journal_prefixes_preserved=True,actual_allocation_verified=False,
        actual_broker_tax_debit_verified=False,qualified_win_rate=None,elapsed_seconds=time.monotonic()-started)
    with (PUB/'verification.json').open('x') as f:
        json.dump(output,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':
    try:verify()
    except Exception as exc:
        with (PUB/f'audit_failure_{time.time_ns()}.json').open('x') as f:json.dump(dict(error=repr(exc)),f)
        raise
