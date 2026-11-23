"""Allow a separately evidenced interruption before a transfer can post."""
from decimal import Decimal
import subprocess
import sys
from unittest.mock import patch

import verify_huatai_transfer_v186 as audit
from run_cash_conservation_v139 import ROOT, read, sha
from run_rights_replay_v113 import rows


def run(protocol, amendment):
    spec = read(amendment)
    assert (ROOT/amendment).read_bytes() == subprocess.check_output(
        ['git', 'show', 'HEAD:' + amendment], cwd=ROOT)
    assert spec['replay_protocol'] == protocol and sha(protocol) == spec['replay_protocol_sha256']
    for name, expected in spec['frozen_sha256'].items():
        assert sha(name) == expected, name

    original_check = audit.check_case
    observed_before_credit = []

    def check_case(record, detail, prior, source, exposure):
        replay, result = record['replay_detail'], record['result']
        credit = [row for row in replay['simulated_journal'] if row['kind'] == 'SIMULATED_PURE_TRANSFER_CREDIT']
        if credit:
            return original_check(record, detail, prior, source, exposure)
        stop = result['first_interruption']
        assert prior['net_return'] is None and result['net_return'] is None
        assert record['earliest_possible_change_record_close'] == source['record_date']
        assert detail['candidates'] == replay['candidates']
        assert stop and stop['symbol'] != source['symbol']
        assert (stop['date'], stop['clock']) == (source['first_listing_date'], 'PRE_OPEN')
        assert stop['reason'] == 'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT'
        for name in ('orders', 'equity', 'simulated_journal'):
            before, after = ([r for r in trace[name] if r['date'] < source['record_date']]
                             for trace in (detail, replay))
            assert rows(before) == rows(after), name
        fills = [row for row in replay['orders'] if row['symbol'] == source['symbol'] and row['filled_qty']]
        buy, = fills
        assert buy['side'] == 'buy' and buy['date'] <= source['record_date']
        assert buy['filled_qty'] == exposure['record_close_shares']
        assert Decimal(source['transfer_per_share']) * buy['filled_qty'] == exposure['projected_new_shares']
        assert not any(lot.get('event_id', '').startswith('v186_') for lot in replay['physical_lots'])
        assert not any(claim['event']['event_id'].startswith('v186_') for claim in replay['claims'])
        observed_before_credit.append((result['model'], result['slippage_bps']))
        return dict(model=result['model'], slippage_bps=result['slippage_bps'],
                    credited_shares=0, sold_shares=0, net_pnl_cny=None,
                    potential_unposted_shares=exposure['projected_new_shares'],
                    remaining_interruption=stop)

    original_write = audit.write

    def write(path, report):
        assert sorted(observed_before_credit) == [('ridge', bps) for bps in (5, 10, 20)]
        original_write(path, dict(report, audit_amendment=amendment, audit_amendment_sha256=sha(amendment),
                                 cases_interrupted_before_credit=len(observed_before_credit)))

    with patch.object(audit, 'check_case', check_case), patch.object(audit, 'write', write):
        audit.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1], sys.argv[2])
