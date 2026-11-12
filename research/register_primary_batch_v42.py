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
    pub = 'reports_v3/asr_v41/'
    summary = json.loads((ROOT/pub/'summary.json').read_text())
    audit = json.loads((ROOT/pub/'verification.json').read_text())
    assert audit['status']=='PASS'
    for name,digest in summary['output_sha256'].items():
        assert sha(name)==digest, name
    first = {}
    for account in summary['accounts']:
        r = account['first_interruption']
        key = (r['symbol'],r['ex_date'])
        if key not in first:
            first[key] = dict(symbol=key[0],ex_date=key[1],first_interruption_date=r['date'],
                clock=r['clock'],reason=r['reason'],accounts=[],discovery_role='FIRST_INTERRUPTION')
        first[key]['accounts'].append(account['account'])
    items = list(first.values())
    start = min(e['ex_date'] for e in items)
    end = str(date.fromisoformat(start)+timedelta(days=45))
    candidates, inputs = {}, list(summary['output_sha256'])
    for strategy in sorted({a['strategy'] for a in summary['accounts']}):
        name = f'data_research/asr_v41/{strategy}__5bps__candidates.csv'
        # Read only frozen selection identities; execution outcomes and PnL are unused.
        frame = pd.read_csv(ROOT/name,usecols=['signal_date','symbol'],dtype=str)
        candidates[strategy] = frame.groupby('symbol').signal_date.min().to_dict()
    catalog_name = pub+'event_readiness.csv'
    catalog = pd.read_csv(ROOT/catalog_name,dtype=str).fillna('')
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
    spec = json.loads((ROOT/'research/asr_v41_first_interruptions.json').read_text())
    spec.update(phase='v42-first-interruptions-and-chronological-primary-batch',
        registered_at=datetime.now(timezone.utc).isoformat(),events=items,
        selection_rule='All first v41 barriers, then first24 unverified candidate-linked events by ex_date,symbol in a45-calendar-day window; no PnL or execution outcomes used.',
        lookahead=dict(start=start,end=end,maximum_extra_events=24,eligible_extra_events=len(eligible),
            selected_extra_events=len(extra),first_interruption_events=len(first),
            candidate_relation='A frozen Top20 signal strictly before ex_date; not evidence of record-date holdings.'),
        qualified_win_rate=None)
    spec['collection'].update(maximum_requests=240,maximum_pdf_documents=60)
    spec['rules'][4]='Replay all12 from2013-01-04 on3350 sessions,unchanged4 strategies and5/10/20bps. Old inputs must reproduce full v41 outputs,old known prefixes and all choices remain.'
    spec['rules'] += ['Preserve all13 paid tax claims:9 settled old claims plus4 open ASR netting claims across3 cost scenarios; no premature final PnL or duplicate tax debit.',
        'Extra events accelerate source collection only; all first barriers remain mandatory. Empty accounts on an extra event mean exposure not established,not zero holdings.',
        'All selected accessible PDFs require text and rendered-page review. Freeze any source overlay/action adapter before replay. Unreviewed or incomplete events cannot clear an interruption.']
    inputs += [pub+n for n in ['summary.json','verification.json','execution_causality.json','historical_claim_lifecycle.csv','historical_netting_path.json']]
    inputs += ['physical_replay_v37.py','mixed_settlement_v37.py','models_v3/bundle.joblib',
               'research/register_primary_batch_v42.py']
    spec['input_sha256'] = {p:sha(p) for p in sorted(set(inputs))}
    with (ROOT/'research/asr_v42_primary_batch.json').open('x') as f:
        json.dump(spec,f,ensure_ascii=False,indent=2);f.write('\n')
    with (ROOT/pub/'next_event_queue.json').open('x') as f:
        json.dump(dict(selection_rule='Union of every account first chronological interruption, never PnL',
            events=list(first.values()),additional_registered_lookahead_events=len(extra),
            next_registration='research/asr_v42_primary_batch.json',qualified_win_rate=None),f,ensure_ascii=False,indent=2);f.write('\n')
    print('REGISTERED',len(first),'mandatory first events +',len(extra),'chronological extras;',len(eligible),'eligible')


if __name__=='__main__':
    register()
