"""Register all first barriers plus a bounded chronological source-review batch."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(name):
    return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()


def register():
    pub = 'reports_v3/asr_v46/'
    summary = json.loads((ROOT/pub/'summary.json').read_text())
    audit = json.loads((ROOT/pub/'verification.json').read_text())
    assert audit['status']=='PASS'
    for name,digest in summary['output_sha256'].items():
        assert sha(name)==digest, name
    catalog = pd.read_csv(ROOT/pub/'event_readiness.csv',dtype=str).fillna('')
    first = {}
    for account in summary['accounts']:
        r = account['first_interruption']
        ex = r.get('ex_date')
        if ex is None:
            # Existing scope guards report a record-close clock and symbol only.
            # Resolve against one exact already-certified catalog row; no date inference.
            matched = catalog[catalog.symbol.eq(r['symbol']) & catalog.record_date.eq(r['date'])
                              & catalog.record_date_primary_verified.eq('True')]
            assert r['clock']=='RECORD_CLOSE' and len(matched)==1
            ex = matched.iloc[0].ex_date
        key = (r['symbol'],ex)
        if key not in first:
            first[key] = dict(symbol=key[0],ex_date=key[1],first_interruption_date=r['date'],
                clock=r['clock'],reason=r['reason'],accounts=[],discovery_role='FIRST_INTERRUPTION')
        first[key]['accounts'].append(account['account'])
    items = list(first.values())
    start = min(e['ex_date'] for e in items)
    end = str(date.fromisoformat(start)+timedelta(days=45))
    candidates, inputs = {}, list(summary['output_sha256'])
    for strategy in sorted({a['strategy'] for a in summary['accounts']}):
        name = f'data_research/asr_v46/{strategy}__5bps__candidates.csv'
        # Read only frozen selection identities; execution outcomes and PnL are unused.
        frame = pd.read_csv(ROOT/name,usecols=['signal_date','symbol'],dtype=str)
        candidates[strategy] = frame.groupby('symbol').signal_date.min().to_dict()
    catalog_name = pub+'event_readiness.csv'
    eligible = []
    for r in catalog.sort_values(['ex_date','symbol']).to_dict('records'):
        key = (r['symbol'],r['ex_date'])
        verified = (r['record_date_primary_verified']=='True' or r['record_date_primary_verified_v12']=='True'
                    or r['cash_adapter_ready']=='True')
        if key in first or verified or not start <= r['ex_date'] <= end:
            continue
        possible = {s:dates[r['symbol']] for s,dates in candidates.items()
                    if r['symbol'] in dates and dates[r['symbol']] < r['ex_date']}
        if possible:
            eligible.append(dict(symbol=r['symbol'],ex_date=r['ex_date'],accounts=[],
                discovery_role='CHRONOLOGICAL_LOOKAHEAD',possible_candidate_first_signal=possible,
                actual_record_entitlement_verified=False))
    extra = eligible[:24]
    items += extra
    assert len({(e['symbol'],e['ex_date']) for e in items})==len(items)
    assert sum(len(e['accounts']) for e in items)==12
    for i,e in enumerate(items):
        day = date.fromisoformat(e['ex_date'])
        e.update(index=i,query_start=str(day-timedelta(days=120)),query_end=str(day+timedelta(days=45)),
                 new_issuer_discovery=True)
    spec = json.loads((ROOT/'research/asr_v46_primary_batch.json').read_text())
    spec.update(phase='v47-first-interruptions-and-chronological-primary-batch',
        registered_at=datetime.now(timezone.utc).isoformat(),events=items,
        selection_rule='All first v46 barriers, then first24 unverified candidate-linked events by ex_date,symbol in a45-calendar-day window; no PnL or execution outcomes used.',
        lookahead=dict(start=start,end=end,maximum_extra_events=24,eligible_extra_events=len(eligible),
            selected_extra_events=len(extra),first_interruption_events=len(first),
            candidate_relation='A frozen Top20 signal strictly before ex_date; not evidence of record-date holdings.'),
        qualified_win_rate=None)
    spec['collection'].update(maximum_requests=240,maximum_pdf_documents=60)
    spec['rules'] = [
        'Register every first v46 barrier and first24 chronological eligible source events before collection;never select by PnL.',
        'Only free approved official issuer sources;one network worker,full directory pagination. Keep proposals,opinions,updates and corrections distinct from implementation.',
        'Read every selected accessible PDF text and rendered pages. Freeze literal dates,terms and separate evidence-method/settlement changes before new replay.',
        'Missing cash,bonus,transfer,credit,tax terms remain null. Proposal or annual zero needs unamended matching shareholder approval and implementation;table zero needs complete headers and literal total-row zero.',
        'Common-start12 accounts on3350 sessions,4 unchanged strategies,200000CNY,100% short-term cap,5/10/20bps. Full old12-input reproduction first;preserve all candidate scores/ranks and old known prefixes.',
        f"Preserve all{audit['totals']['claims']} entitlement identities/static terms,{audit['totals']['paid_claims']} paid claims,{audit['totals']['tax_disposals']} prior disposals and{audit['totals']['mixed_credits']} share credits. State changes are observations,not targets.",
        'Retain all asr unresolved tax lots and unpaid Jiangshan entitlements;preserve each prior journal/disposal prefix. A record-close interruption is not known zero holding. Dabeinong guard has no ex_date field;resolve only one exact certified symbol/record-date catalog match.',
        'For sz002385 retain actual implementation cash0.1798148 and transfer0.9989711,not proposal0.18/1. Seek explicit bonus terms and exact allocation evidence;never round fractional shares to force passage.',
        'For sh600535 precise credit clock is not listing date;do not equate pay/ex dates or infer bonus tax basis. Existing annual/adoption transfer0 alone does not unblock settlement.',
        'For sz002524 annual/adoption plan corroboration does not repair implementation002528 header. Require official correction or independent matching execution-clock source;no guessed issuer repair.',
        'For sh600369 establish official identity,record date and full implementation terms. For already reviewed blocked events seek only missing evidence and reuse exact frozen sources;do not equate a new batch with a new review.',
        'No retraining,parameter search,start changes or result-driven selection. All-domain net metrics/qualified win rate remain null pending complete settlement and PIT acceptance.'
    ]
    inputs += [pub+n for n in ['summary.json','verification.json','execution_causality.json','historical_claim_lifecycle.csv','retained_asr_netting_path.json']]
    inputs += ['physical_replay_v37.py','mixed_settlement_v37.py','physical_replay_v45.py','transfer_settlement_v45.py','models_v3/bundle.joblib',
               'research/register_primary_batch_v47.py']
    spec['input_sha256'] = {p:sha(p) for p in sorted(set(inputs))}
    with (ROOT/'research/asr_v47_primary_batch.json').open('x') as f:
        json.dump(spec,f,ensure_ascii=False,indent=2);f.write('\n')
    with (ROOT/pub/'next_event_queue.json').open('x') as f:
        json.dump(dict(selection_rule='Union of every account first chronological interruption, never PnL',
            events=list(first.values()),additional_registered_lookahead_events=len(extra),
            next_registration='research/asr_v47_primary_batch.json',qualified_win_rate=None),f,ensure_ascii=False,indent=2);f.write('\n')
    print('REGISTERED',len(first),'mandatory first events +',len(extra),'chronological extras;',len(eligible),'eligible')


if __name__=='__main__':
    register()
