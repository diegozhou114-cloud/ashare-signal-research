"""CSV score compatibility for the immutable v81 quote evaluator.

Match the original v80 signal's explicit float64 score serialization. Features,
weights, rank ordering, tolerances and all quote evaluation rules stay frozen.
"""
import argparse

import asr_quote_eval_v81 as base


def signal_inputs(profile):
    signal = base.read(profile['signal']); base.committed(base.ROOT / profile['signal'])
    if signal['phase'] != 'v80-current-screened-three-model-forward-seal':
        raise ValueError('Unregistered signal type')
    forward = base.read(base.checked(signal['protocol'],signal['protocol_sha256']))
    for path,digest in forward['frozen_sha256'].items():
        base.checked(path,digest)
    panel = base.pd.read_parquet(base.checked(signal['common_input']['file'],signal['common_input']['sha256']))
    if panel.symbol.duplicated().any() or not panel.date.eq(signal['signal_date']).all() or len(panel) != signal['candidates']:
        raise ValueError('Changed original candidate matrix')
    rankings,common_columns = {},None
    if set(signal['rankings']) != {'asr','ridge','asr_ranker_v58'}:
        raise ValueError('All three sealed models required')
    for name,item in signal['rankings'].items():
        frame = base.pd.read_csv(base.checked(item['file'],item['sha256']))
        bundle = base.joblib.load(base.checked(forward['models'][name],item['model_sha256']))
        columns = list(bundle['features'])
        if common_columns is not None and columns != common_columns:
            raise ValueError('Different three-model feature lists')
        common_columns = columns
        if len(columns) != 66 or any(panel[c].dtype != base.np.dtype('float32') for c in columns):
            raise ValueError('Changed model inputs')
        scores = base.np.asarray(bundle['model'].predict(panel[columns]),dtype=float)
        if len(scores) != len(panel) or not base.np.isfinite(scores).all():
            raise ValueError('Invalid frozen model scores')
        expected = panel[['date','symbol','turnover20']].assign(score=scores)
        expected = expected.sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        base.pd.testing.assert_frame_equal(frame,expected,check_exact=False,rtol=1e-14,atol=1e-14)
        if item['common_input_sha256'] != signal['common_input']['sha256']:
            raise ValueError('Different ranking denominator')
        rankings[name] = frame
    return signal,rankings,sorted(panel.symbol.tolist())


def call(action,*args):
    original = base.signal_inputs
    base.signal_inputs = signal_inputs
    try:
        return getattr(base,action)(*args)
    finally:
        base.signal_inputs = original


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    p = commands.add_parser('prepare'); p.add_argument('profile'); p.add_argument('--day',required=True)
    p.add_argument('--context-protocol',required=True); p.add_argument('--source-capture'); p.add_argument('--factor-profile')
    p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract')
    commands.add_parser('evaluate').add_argument('profile')
    args = parser.parse_args()
    if args.action == 'prepare':
        result = call('prepare',args.profile,args.day,args.context_protocol,args.source_capture,args.factor_profile,args.maximum_http_requests)
    elif args.action == 'observe':
        result = call('observe',args.contract)
    else:
        result = call('evaluate',args.profile)
    print(str(result.relative_to(base.ROOT)))
