"""Resume only affected cash cases while retaining the audited control traces."""
import sys
from unittest.mock import patch

import replay_adopted_cash_batch_v270 as established
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import current_cases, key, read, sha


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    if action == 'audit':
        established.run(action, protocol)
        return

    eligible = {key(case) for case in read(spec['census'])['target_interruptions']}
    controls = {}
    for detail, parent, *_ in current_cases(spec):
        identity = key(parent['result'])
        if identity[0] in spec['anchors'] and identity not in eligible:
            controls[identity] = (parent['result'], detail)
    assert len(controls) + len(eligible) == spec['expected_replays']
    old_dates = {tuple(item['identity']):item for item in read(spec['earlier_record_dates'])['cases']}
    source = established.engine.execute

    def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
        identity = (sessions[0].date().isoformat(), model, bps)
        if identity in controls:
            return controls[identity]
        assert identity in eligible
        old = old_dates.get(identity)
        if old:
            mask = catalog.symbol.eq(old['symbol']) & catalog.record_date.eq(old['record_date'])
            assert mask.sum() == 1
            catalog = catalog.copy()
            catalog.loc[mask, 'record_date_primary_verified'] = True
        return source(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

    with patch.object(established.engine, 'execute', execute):
        established.run(action, protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
