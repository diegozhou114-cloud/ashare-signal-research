"""Observe one frozen cohort with both quote legs required during collection."""
import argparse
from unittest.mock import patch

from asr_forward_akshare_v80 import current_context, target_window
from asr_session_market_data import collect
from asr_signal_audit_v87 import committed, read
from research import observe_archived_top20 as archived
from research import observe_completed_session_batch as batch


def observe(protocol, previous=None, factor_profile=None):
    committed(protocol)
    spec = read(protocol)
    profile, = spec['archived_profiles']
    committed(profile)
    profile_spec = read(profile)
    batch_ranking = profile_spec.get('status') == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
    if batch_ranking:
        signal_day = profile_spec['day']
    else:
        committed(profile_spec['signal'])
        signal_day = read(profile_spec['signal'])['signal_date']

    def collect_legs(symbols, start, end, output, **kwargs):
        _, benchmark, _ = current_context(dict(day=end, context_protocol=spec['market_contexts'][-1]))
        sessions = benchmark.date.tolist()
        windows = [target_window(signal_day, sessions, horizon) for horizon in (1, 3, 5)]
        window, = (window for window in windows if window['exit_date'] == end)
        return collect(symbols, start, end, output, required_sessions=[window['entry_date']],
                       factor_profile=factor_profile, **kwargs)

    observer = batch.observe if batch_ranking else archived.observe
    with patch.object(archived, 'collect', collect_legs):
        observer(protocol, previous)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('--previous')
    parser.add_argument('--factor-profile', help='Registered same-session Sina factor snapshot')
    args = parser.parse_args()
    observe(args.protocol, args.previous, args.factor_profile)
