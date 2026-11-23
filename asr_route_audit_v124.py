"""Rebuild the same route with independently bound pre-suspension coverage."""
import math

import pandas as pd

from asr_signal_audit_v87 import (PROVIDERS, add, http_rows, path, raw_pair,
    read, require, sha, stamp)


def accepted_coverage(attempt, raw, required, minimum_rows):
    days = raw.date
    require(days.is_unique and days.is_monotonic_increasing, 'Invalid worker dates')
    missing = sorted(set(required) - set(days))
    check = dict(accepted=len(raw) >= minimum_rows and not missing,rows=len(raw),minimum_rows=minimum_rows,
        missing_required_sessions=missing,absence_proves_suspension=False)
    require(attempt.get('coverage') == check and attempt['accepted'] is check['accepted'], 'Changed coverage decision')
    return check['accepted']


def routing(route, spec, vendor, evidence, unavailable, invalid, generated):
    symbol = route['symbol']; required = spec.get('required_sessions_by_symbol', {}).get(symbol, [spec['day']])
    require(route['start'] == spec['history_start'] and route['end'] == spec['day']
        and route['required_sessions'] == required and route['minimum_rows'] == 1
        and route['absence_proves_suspension'] is False, 'Changed date coverage contract')
    selected, rows, calls, position = None,None,0,0
    dispatched_before = False
    for provider in PROVIDERS:
        require(position < len(route['attempts']), 'Missing provider attempt')
        attempt = route['attempts'][position]; position += 1
        require(attempt['provider'] == provider, 'Provider order changed')
        if provider in unavailable:
            require(attempt == dict(provider=provider,skipped=True,reason=unavailable[provider]), 'Wrong circuit skip')
            continue
        elapsed,gap = attempt['provider_elapsed_seconds'],attempt['fallback_dispatch_gap_seconds']
        require(type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed >= 0, 'Invalid elapsed time')
        require((gap is None and not dispatched_before) or (dispatched_before and type(gap) in (int,float) and math.isfinite(gap) and gap >= 0), 'Invalid fallback timing')
        dispatched_before = True
        worker = vendor / provider
        request = read(add(evidence,worker / 'worker_request.json'))
        require(request == dict(directory=str(worker.resolve()),provider=provider,symbol=symbol,
            start=spec['history_start'],end=spec['day']), 'Wrong worker request')
        result = attempt['worker']
        require(result['provider'] == provider and result['symbol'] == symbol, 'Wrong worker identity')
        if result.get('error_type') == 'HARD_DEADLINE':
            require(result == read(add(evidence,worker / 'deadline.json')) and result['child_reaped'], 'Unreaped deadline')
        elif (worker / 'result.json').exists():
            require(result == read(add(evidence,worker / 'result.json')), 'Changed worker result')
        else: require(result.get('error_type') == 'WORKER_EXIT', 'Missing worker result')
        current,count = http_rows(worker,provider,symbol,spec['day'],stamp(spec['registered_at']),generated,evidence,successful=result['ok'])
        calls += count
        if result['ok']:
            raw,_ = raw_pair(current,provider,symbol,spec['history_start'],spec['day'])
            actual = pd.read_parquet(add(evidence,result['bars'],result['bars_sha256']))
            pd.testing.assert_frame_equal(actual,raw,check_dtype=False,check_exact=True)
            require(actual.date.between(spec['history_start'],spec['day']).all(), 'Worker dates outside range')
            require('validation_error' not in attempt, 'Successful raw provenance failed validation')
            if accepted_coverage(attempt,actual,required,1):
                selected,rows = result,current; invalid[provider] = 0; break
        else:
            require(attempt['accepted'] is False and 'coverage' not in attempt, 'Failed worker accepted')
            if result['category'] == 'UNAVAILABLE': unavailable[provider] = result.get('error_type','UNAVAILABLE')
            else:
                invalid[provider] += 1
                if invalid[provider] >= 3: unavailable[provider] = 'THREE_INVALID_PAIRS'
    require(position == len(route['attempts']) and selected is not None and route['ok']
        and route['selected_provider'] == selected['provider']
        and route['unavailable_for_remainder_of_run'] == unavailable, 'Changed coverage routing state')
    return selected,rows,calls
