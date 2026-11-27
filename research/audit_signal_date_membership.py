"""Compare historical BaoStock rosters with the frozen candidate intervals and scores."""
import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys

import pandas as pd

from asr_forward_v53 import main_board
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


BAOSTOCK_PAGE_SIZE = 2000


def membership(path, day):
    payload = read(path)
    if (payload['date'] != day or payload['error_code'] != '0'
            or payload['fields'] != ['code', 'tradeStatus', 'code_name'] or not payload['rows']):
        raise ValueError('Missing or invalid historical membership response')
    # The SDK can stop at a failed page request while retaining a success code.
    # Archived responses have no record of a terminal empty page.
    if len(payload['rows']) % BAOSTOCK_PAGE_SIZE == 0:
        raise ValueError('Unconfirmed final BaoStock page')
    table = {}
    for identifier, status, _ in payload['rows']:
        symbol = identifier.replace('.', '')
        if main_board(symbol):
            if status not in ('0', '1') or symbol in table:
                raise ValueError('Unknown status or duplicate equity identity')
            table[symbol] = status
    if not table:
        raise ValueError('Missing main-board membership')
    return table


def audit_day(day, roster, identities, ranked):
    candidate = set(identities.loc[
        identities.candidate_from.le(day)
        & (identities.candidate_until_exclusive.isna() | identities.candidate_until_exclusive.gt(day)), 'symbol'])
    return dict(day=day, roster_members=len(roster), active_symbols=sum(value == '1' for value in roster.values()),
                interval_members=len(candidate), scored_members=len(ranked),
                vendor_only=sorted(roster.keys() - candidate), interval_only=sorted(candidate - roster.keys()),
                scored_absent=sorted(ranked - roster.keys()),
                scored_with_vendor_no_trade=sorted(symbol for symbol in ranked if roster.get(symbol) == '0'))


def capture_membership(day, path):
    if not path.exists():
        try:
            subprocess.run([sys.executable, 'asr_lifecycle_ingest.py', '--worker', 'membership',
                            '--date', day, '--output', str(path)], cwd=ROOT, timeout=45,
                           check=True, capture_output=True)
        except subprocess.SubprocessError as error:
            if not path.exists():
                raise ValueError(type(error).__name__) from error
    return membership(str(path.relative_to(ROOT)), day)


def run(protocol, limit):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        if sha(file) != digest:
            raise ValueError('Changed membership audit input: ' + file)
    clock = read(spec['clock'])
    score_input = read(spec['score_receipt'])
    if sha(score_input['scores']) != score_input['scores_sha256']:
        raise ValueError('Changed frozen scores')
    calendar = pd.read_csv(ROOT / clock['calendar'], usecols=['date']).date
    days = calendar[calendar.between(clock['start'], clock['end'])].iloc[::5].tolist()
    if len(days) != len(set(days)):
        raise ValueError('Repeated benchmark sessions')
    recent = [day for day in days if day >= spec['recent_start']]
    work_days = list(dict.fromkeys([*spec['control_days'], *recent, *days]))
    if limit:
        work_days = work_days[:limit]
    if not set(spec['control_days']).issubset(set(calendar)):
        raise ValueError('Control date is outside the benchmark calendar')
    identities = pd.read_csv(ROOT / spec['identities'], dtype=str)
    scores = pd.read_parquet(ROOT / score_input['scores'], columns=['date', 'symbol'])
    scores['date'] = scores.date.dt.strftime('%Y-%m-%d')
    score_groups = {day: set(frame.symbol) for day, frame in scores[scores.date.isin(work_days)].groupby('date')}
    output = ROOT / spec['data_directory']
    output.mkdir(parents=True, exist_ok=True)
    receipts = []
    for day in work_days:
        original = ROOT / spec['control_files'][day] if day in spec['control_files'] else output / f'{day}.json'
        attempts = []
        for target in (original, output / f'{day}.retry.json'):
            file = str(target.relative_to(ROOT))
            try:
                roster = capture_membership(day, target)
            except (OSError, ValueError) as error:
                attempts.append(dict(source=file, source_sha256=sha(file) if target.exists() else None,
                                     error=str(error)))
            else:
                counts = audit_day(day, roster, identities, score_groups.get(day, set()))
                receipts.append(dict(counts, status='OBSERVED', source=file, source_sha256=sha(file),
                                     failed_attempts=attempts))
                break
        else:
            receipts.append(dict(day=day, status='UNAVAILABLE', failed_attempts=attempts))
        if len(receipts) % 10 == 0:
            print(day, len(receipts), '/', len(work_days), flush=True)
    counts = Counter(r['status'] for r in receipts)
    report = ROOT / (spec['report'] if limit is None else spec['pilot_report'])
    report.parent.mkdir(parents=True, exist_ok=True)
    write(report, dict(status='HISTORICAL_VENDOR_MEMBERSHIP_COMPARISON',
        protocol_sha256=sha(protocol), scheduled_signal_dates=len(days), queried_dates=len(work_days),
        observed_dates=counts['OBSERVED'], unavailable_dates=counts['UNAVAILABLE'],
        uses_vendor_names_for_pit=False, exact_point_in_time_membership_certified=False,
        comparisons=receipts))
    print(dict(counts), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    run(args.protocol, args.limit)
