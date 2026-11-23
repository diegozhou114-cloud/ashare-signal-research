"""Include both registered capture attempts while counting each signal day once."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from unittest.mock import patch

import asr_four_model_gate_v147 as gate
import asr_four_model_statistics_v90 as frozen

ROOT = frozen.ROOT


def run(context_protocol):
    settings = frozen.load_settings()
    frozen.committed(ROOT/context_protocol)
    context = frozen.read(context_protocol)
    _, benchmark, context_audit = frozen.current_context(dict(day=context['day'],context_protocol=context_protocol))
    sessions = benchmark.date.tolist()
    frozen.scheduled_dates(sessions,settings)
    public = ROOT/context['report_directory']
    files = [ROOT/context_protocol, ROOT/frozen.PROTOCOL, public/'summary.json', public/'context_audit.json',
             ROOT/context_audit['current_universe']]
    inputs = {str(p.relative_to(ROOT)):frozen.sha(p) for p in files}
    paths_by_day = {}
    for version in (86,146):
        root = ROOT/'research/asr_daily_contracts'
        candidates = root.glob(f'*/four_model_forward_v{version}.json')
        known = set()
        for path in sorted(candidates):
            if path.parent.name > sessions[-1]:
                continue
            protocol = str(path.relative_to(ROOT))
            spec = frozen.read(protocol)
            if spec['day'] != path.parent.name:
                raise ValueError('Mismatched cohort date')
            paths_by_day.setdefault(spec['day'],[]).append(protocol)
            known.add(spec['day'])
            inputs[protocol] = frozen.sha(path)
        for base in ('data_research','reports_v3'):
            for path in (ROOT/base/f'asr_v{version}/cohorts').glob('*'):
                if path.is_dir() and path.name <= sessions[-1] and path.name not in known:
                    raise ValueError('Cohort directory without a registered protocol')
    cohorts, attempts = {}, {}
    for day, protocols in sorted(paths_by_day.items()):
        attempted = []
        for protocol in protocols:
            with gate.scope_for(protocol), patch.object(frozen,'gate',gate):
                spec, _ = frozen.forward.load_profile(protocol)
                public = ROOT/spec['report_directory']
                if (ROOT/spec['signal']).exists() or (public/'failed_capture.json').exists():
                    attempted.append(frozen.verified_cohort(protocol,sessions,settings))
                else:
                    attempted.append(dict(protocol=protocol,status='REGISTERED_NO_SIGNAL',
                        selections=None,horizons={},capture_evidence_sha256={}))
        successful = [r for r in attempted if r['status'] == 'AUDITED_SIGNAL']
        if len(successful) > 1:
            raise ValueError('Duplicate successful cohort on '+day)
        selected = successful[0] if successful else attempted[-1]
        cohorts[day] = selected
        attempts[day] = attempted
    result = frozen.aggregate(sessions,cohorts,settings)
    result.update(phase='v147-paired-four-model-cohorts-including-three-source-capture',
        generated_at=datetime.now(timezone.utc).isoformat(),inputs_sha256=inputs,cohort_evidence=cohorts,
        registered_attempts=attempts,new_http_requests=0,new_training_runs=0,new_account_replays=0)
    key = hashlib.sha256(json.dumps(dict(inputs=inputs,attempts=attempts),sort_keys=True).encode()).hexdigest()
    directory = ROOT/'reports_v3/asr_v147/four_model_statistics'/key
    directory.mkdir(parents=True,exist_ok=False)
    target = directory/'summary.json'
    frozen.write_json(target,result)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context-protocol',required=True)
    print(run(parser.parse_args().context_protocol).relative_to(ROOT))
