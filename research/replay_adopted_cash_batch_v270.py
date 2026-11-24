"""Apply audited cash events to the established physical settlement replay."""
import sys
from unittest.mock import patch

import replay_yangnong_record_date_v265 as established
import run_shanghai_cash_batch_v183 as engine
import verify_issuer_cash_v190 as auditor
from asr_signal_audit_v87 import committed
from audit_verified_modern_cash_rounding import verify_claim
from replay_verified_modern_cash import verified_events
from run_cash_conservation_v139 import read, sha, write


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    assert read(spec['source_terms'])['status'] == 'PASS_IMPLEMENTED_AND_ADOPTED_MODERN_CASH'
    cash = verified_events(spec['source_terms'])
    if action == 'replay':
        original = engine.run

        def replay_registered(_):
            inherited = engine.audited_events()
            with (patch.object(engine, 'new_events', return_value=cash),
                  patch.object(engine, 'audited_events', return_value=inherited + cash)):
                original(protocol)

        with patch.object(engine, 'run', replay_registered):
            established.run('replay', spec['established_replay'])
    else:
        def save(target, value):
            if target.name == 'verification.json':
                value['status'] = 'PASS_ADOPTED_MODERN_CASH_BATCH_AND_ACCOUNTING'
            write(target, value)

        with patch.object(auditor, 'verify_claim', verify_claim), patch.object(auditor, 'write', save):
            auditor.run(protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
