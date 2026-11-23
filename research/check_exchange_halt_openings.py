"""Check ambiguous first-day exchange halts against exact archived trade-status rows."""
import socket
import subprocess
import sys
import time

from asr_forward_baostock_v54 import query
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def worker(protocol):
    import baostock

    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    scope = spec['targets']
    assert len(scope) == spec['maximum_history_queries']
    output, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    output.mkdir(parents=True)
    public.mkdir(parents=True)
    socket.setdefaulttimeout(5)
    login = baostock.login()
    write(output / 'login.json', dict(code=login.error_code, message=login.error_msg))
    if login.error_code != '0':
        raise ConnectionError(login.error_msg)
    results = []
    try:
        for index, target in enumerate(scope):
            if index:
                time.sleep(.25)
            symbol, day = target['symbol'], target['date']
            file = output / f'{symbol}-{day}.json'
            try:
                bars = query(baostock, symbol, '3', day, day, file)
                assert bars.date.tolist() == [day]
                result = dict(outcome='OBSERVED_EXACT_DAY', vendor_state=bars.to_dict('records')[0])
            except (ValueError, AssertionError) as exc:
                result = dict(outcome='UNKNOWN', info=str(exc))
            result.update(symbol=symbol, date=day, file=str(file.relative_to(ROOT)), sha256=sha(file))
            results.append(result)
    finally:
        baostock.logout()
    write(public / 'collection.json', dict(protocol_sha256=sha(protocol), records=results,
                                           primary_status_certified=False, qualified_win_rate=None))
    print('Completed exact-day receipts', len(results))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'worker':
        worker(sys.argv[2])
    else:
        subprocess.run([sys.executable, __file__, 'worker', sys.argv[1]], check=True, timeout=65)
