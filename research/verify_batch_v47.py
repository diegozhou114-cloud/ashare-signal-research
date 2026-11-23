"""Independently select the next source batch using only identities in SQLite."""
import csv
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v46'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    name = ROOT/'research/asr_v47_primary_batch.json'
    spec = json.loads(name.read_text())
    summary = json.loads((PUB/'summary.json').read_text())
    for p,h in spec['input_sha256'].items():
        assert sha(ROOT/p) == h, p
    import_catalog=list(csv.DictReader((PUB/'event_readiness.csv').open()))
    mandatory = {}
    for a in summary['accounts']:
        e = a['first_interruption']
        ex=e.get('ex_date')
        if ex is None:
            matches=[r for r in import_catalog if r['symbol']==e['symbol'] and r['record_date']==e['date']
                     and r['record_date_primary_verified']=='True']
            assert e['clock']=='RECORD_CLOSE' and len(matches)==1
            ex=matches[0]['ex_date']
        mandatory.setdefault((e['symbol'],ex),[]).append(a['account'])
    actual_first = {(e['symbol'],e['ex_date']):e['accounts'] for e in spec['events'] if e['discovery_role'] == 'FIRST_INTERRUPTION'}
    assert actual_first == mandatory
    start = min(x for _,x in mandatory)
    end = str(date.fromisoformat(start)+timedelta(days=45))
    assert spec['lookahead']['start'] == start and spec['lookahead']['end'] == end
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE event(symbol TEXT,ex_date TEXT,verified INTEGER)')
    conn.execute('CREATE TABLE candidate(strategy TEXT,symbol TEXT,signal_date TEXT)')
    conn.execute('CREATE TABLE mandatory(symbol TEXT,ex_date TEXT)')
    conn.executemany('INSERT INTO mandatory VALUES (?,?)',mandatory)
    with (PUB/'event_readiness.csv').open() as f:
        rows = list(csv.DictReader(f))
    conn.executemany('INSERT INTO event VALUES (?,?,?)',[(r['symbol'],r['ex_date'],int(any(r.get(k) == 'True' for k in
        ['record_date_primary_verified','record_date_primary_verified_v12','cash_adapter_ready']))) for r in rows])
    for strategy in sorted({a['strategy'] for a in summary['accounts']}):
        with (ROOT/f'data_research/asr_v46/{strategy}__5bps__candidates.csv').open() as f:
            records = [(strategy,r['symbol'],r['signal_date']) for r in csv.DictReader(f)]
        conn.executemany('INSERT INTO candidate VALUES (?,?,?)',records)
    eligible = conn.execute('''SELECT e.symbol,e.ex_date FROM event e WHERE e.verified=0
        AND e.ex_date BETWEEN ? AND ?
        AND NOT EXISTS (SELECT 1 FROM mandatory m WHERE m.symbol=e.symbol AND m.ex_date=e.ex_date)
        AND EXISTS (SELECT 1 FROM candidate c WHERE c.symbol=e.symbol AND c.signal_date<e.ex_date)
        ORDER BY e.ex_date,e.symbol''',(start,end)).fetchall()
    extras = [e for e in spec['events'] if e['discovery_role'] == 'CHRONOLOGICAL_LOOKAHEAD']
    assert [(e['symbol'],e['ex_date']) for e in extras] == eligible[:24]
    assert len(eligible) == spec['lookahead']['eligible_extra_events']
    for e in extras:
        expected = dict(conn.execute('SELECT strategy,MIN(signal_date) FROM candidate WHERE symbol=? AND signal_date<? GROUP BY strategy',
                                     (e['symbol'],e['ex_date'])).fetchall())
        assert expected == e['possible_candidate_first_signal']
        assert e['accounts'] == [] and not e['actual_record_entitlement_verified']
    assert len(spec['events']) == len(set((e['symbol'],e['ex_date']) for e in spec['events'])) == 28
    assert sum(len(e['accounts']) for e in spec['events']) == 12
    for i,e in enumerate(spec['events']):
        assert e['index'] == i
        assert e['query_start'] == str(date.fromisoformat(e['ex_date'])-timedelta(days=120))
        assert e['query_end'] == str(date.fromisoformat(e['ex_date'])+timedelta(days=45))
    result = dict(status='PASS',method='Independent SQLite EXISTS and ORDER BY over frozen candidate identities',
        source_registration='research/asr_v47_primary_batch.json',registration_sha256=sha(name),
        mandatory_first_events=len(mandatory),eligible_extra_events=len(eligible),selected_extra_events=len(extras),
        window_start=start,window_end=end,new_source_requests=0,new_pnl_read_for_selection=False,
        unknown_extra_exposures_preserved=True,qualified_win_rate=None)
    with (PUB/'batch_selection_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    verify()
