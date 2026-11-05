"""Historical identity candidates, not a certified PIT/tradable universe."""
import json
from pathlib import Path

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from data_sources import is_main


def load_lifecycle(directory):
    directory = Path(directory)
    manifest = json.loads((directory/'manifest.json').read_text())
    if manifest['spec_sha256'] != sha(ROOT/'research/asr_v7_lifecycle_settlement.json'):
        raise ValueError('Changed preregistration')
    frames = []
    for result in manifest['results']:
        if not result['ok']:
            raise ValueError('Failed membership query is not empty membership')
        path = directory/result['file']
        if sha(path) != result['sha256']:
            raise ValueError('Changed lifecycle receipt')
        value = json.loads(path.read_text())
        if value['error_code'] != '0' or len(value['rows']) != result['rows'] or not value['rows']:
            raise ValueError('Invalid lifecycle receipt')
        frame = pd.DataFrame(value['rows'], columns=value['fields'])
        frame['symbol'] = frame.code.str.replace('.', '', regex=False)
        frames.append((result['kind'], result['date'], frame))
    basics = [f for k, _, f in frames if k == 'basic']
    if len(basics) != 1 or sum(k == 'membership' for k, _, _ in frames) != 14:
        raise ValueError('Incomplete lifecycle jobs')
    return basics[0], [(d, f) for k, d, f in frames if k == 'membership']


def load_lineages():
    catalog = json.loads((ROOT/'research/asr_v7_code_lineage.json').read_text())
    manifest = json.loads((ROOT/'data_research/asr_v7/primary/manifest.json').read_text())
    for event in catalog:
        matches = [r for r in manifest if r.get('ok') and r['name'] == event['primary_name']
                   and r['url'] == event['primary_url'] and r['sha256'] == event['primary_sha256']]
        if not event['primary_verified'] or not matches:
            raise ValueError('Unverified code lineage')
        if sha(ROOT/'data_research/asr_v7/primary'/matches[0]['file']) != event['primary_sha256']:
            raise ValueError('Changed code-change primary receipt')
    return catalog


def build_intervals(master, basic, lineages):
    """Outer evidence envelope retains conflicts; never grants trading eligibility."""
    basic = basic[basic.symbol.map(is_main) & basic.type.eq('1')].copy()
    if basic.symbol.duplicated().any() or master.symbol.duplicated().any():
        raise ValueError('Ambiguous duplicate identities need separate resolution')
    old = master.fillna('').set_index('symbol')
    provider = basic.fillna('').set_index('symbol')
    rows = []
    for symbol in sorted(set(old.index) | set(provider.index)):
        e = old.loc[symbol] if symbol in old.index else {}
        b = provider.loc[symbol] if symbol in provider.index else {}
        el, bl = e.get('listing_date', ''), b.get('ipoDate', '')
        ed, bd = e.get('delisting_date', ''), b.get('outDate', '')
        issues = []
        if el and bl and el != bl: issues.append('listing_date_disagreement')
        if ed and bd and ed != bd: issues.append('delisting_date_disagreement')
        starts = [x for x in [el, bl] if x]
        ends = [x for x in [ed, bd] if x]
        if not starts: issues.append('missing_listing_date')
        if e.get('snapshot_status') == 'listed' and bd: issues.append('listing_status_disagreement')
        if e.get('snapshot_status') == 'delisted' and not bd: issues.append('provider_missing_out_date')
        rows.append(dict(symbol=symbol, lineage_id=symbol,
            exchange_listing_date=el, provider_ipo_date=bl,
            exchange_delisting_date=ed, provider_out_date=bd,
            candidate_from=min(starts) if starts else '',
            candidate_until_exclusive=max(ends) if ends else '',
            source_tables=e.get('source_table', 'baostock_basic_only'),
            snapshot_status=e.get('snapshot_status', 'provider_only'),
            interval_issues='|'.join(issues), code_boundary_primary_verified=False,
            strict_pit_eligible=False, tradable_qualified=False))
    result = pd.DataFrame(rows).set_index('symbol', drop=False)
    seen = set()
    for event in lineages:
        old_code, new_code = event['old_symbol'], event['new_symbol']
        if not event['primary_verified'] or not event['quantity_unchanged']:
            raise ValueError('Unverified alias')
        if old_code in seen or new_code in seen or old_code == new_code:
            raise ValueError('Overlapping/chained aliases require explicit resolution')
        seen.update([old_code, new_code])
        if old_code not in result.index or new_code not in result.index:
            raise ValueError('Missing alias identity')
        day = str(pd.Timestamp(event['effective_date']).date())
        result.loc[old_code, 'candidate_until_exclusive'] = day
        # A provider IPO date on the new code describes the issuer, not this code.
        result.loc[new_code, 'candidate_from'] = day
        for code in [old_code, new_code]:
            result.loc[code, 'lineage_id'] = event['lineage_id']
            result.loc[code, 'code_boundary_primary_verified'] = True
    dates = pd.to_datetime(result.candidate_from, errors='coerce')
    ends = pd.to_datetime(result.candidate_until_exclusive, errors='coerce')
    if (dates.notna() & ends.notna() & dates.ge(ends)).any():
        raise ValueError('Invalid identity interval')
    return result.reset_index(drop=True)


def members(intervals, date):
    date = pd.Timestamp(date)
    start = pd.to_datetime(intervals.candidate_from, errors='coerce')
    end = pd.to_datetime(intervals.candidate_until_exclusive, errors='coerce')
    selected = intervals[start.notna() & start.le(date) & (end.isna() | end.gt(date))]
    if selected.lineage_id.duplicated().any():
        raise ValueError('Double-counted economic lineage')
    return selected


def run():
    directory = ROOT/'data_research/asr_v7/lifecycle'
    basic, snapshots = load_lifecycle(directory)
    old_path = ROOT/'data_research/asr_v6/qualified/security_master.csv'
    q = json.loads((ROOT/'reports_v3/asr_v6/data_qualification.json').read_text())
    if sha(old_path) != q['output_sha256'][old_path.name]:
        raise ValueError('Changed original master')
    old = pd.read_csv(old_path, dtype=str).fillna('')
    intervals = build_intervals(old, basic, load_lineages())
    benchmark = ROOT/'data_research/time_extension_v4/bars/sh000300.csv'
    receipt = json.loads((directory/'manifest.json').read_text())
    if sha(benchmark) != receipt['benchmark_sha256']: raise ValueError('Changed calendar')
    calendar = pd.read_csv(benchmark).date
    calendar = calendar[calendar.ge('2013-01-01') & calendar.le('2026-10-23')]
    cohort = {s['symbol'] for s in q['by_symbol'] if s['original_cohort']}
    daily = []
    for day in calendar:
        pool = members(intervals, day)
        daily.append(dict(date=day, candidate_codes=len(pool), economic_lineages=pool.lineage_id.nunique(),
            original_cohort_codes_in_interval=int(pool.symbol.isin(cohort).sum()),
            interval_issue_codes=int(pool.interval_issues.ne('').sum()),
            strict_pit_qualified_codes=0, tradable_qualified_codes=0))
    cross = []
    for day, frame in snapshots:
        observed = frame[frame.symbol.map(is_main)].copy()
        if observed.symbol.duplicated().any(): raise ValueError('Duplicate membership receipt')
        pool = members(intervals, day)
        provider_codes, candidate_codes = set(observed.symbol), set(pool.symbol)
        for symbol in sorted(provider_codes | candidate_codes):
            present, expected = symbol in provider_codes, symbol in candidate_codes
            raw = observed[observed.symbol.eq(symbol)]
            cross.append(dict(date=day, symbol=symbol, provider_present=present,
                candidate_in_interval=expected, match=present == expected,
                provider_trade_status=raw.tradeStatus.iloc[0] if present else '',
                classification='match' if present == expected else
                    ('provider_outside_candidate_interval' if present else 'candidate_absent_from_provider'),
                historical_st_verified=False, strict_pit_eligible=False))
    out = ROOT/'data_research/asr_v7/universe';out.mkdir(parents=True, exist_ok=True)
    pub = ROOT/'reports_v3/asr_v7';pub.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for name, frame in [('identity_intervals', intervals), ('daily_candidate_counts', pd.DataFrame(daily)),
                        ('membership_crosscheck', pd.DataFrame(cross))]:
        path = out/(name+'.csv');frame.to_csv(path, index=False);outputs[path.name] = sha(path)
        if name != 'membership_crosscheck': frame.to_csv(pub/path.name, index=False)
    cross = pd.DataFrame(cross)
    cross[~cross.match].to_csv(pub/'membership_disagreements.csv', index=False)
    report = dict(name='asr', status='HISTORICAL_CANDIDATES_ONLY_BLOCKED',
        exchange_candidates=len(old), union_codes=len(intervals),
        new_provider_codes=sorted(set(intervals.symbol)-set(old.symbol)),
        source_jobs=15, membership_dates=[d for d, _ in snapshots], sessions=len(daily),
        primary_code_changes=2, interval_issue_codes=int(intervals.interval_issues.ne('').sum()),
        listing_disagreements=int(intervals.interval_issues.map(lambda s:'listing_date_disagreement' in s.split('|')).sum()),
        delisting_disagreements=int(intervals.interval_issues.map(lambda s:'delisting_date_disagreement' in s.split('|')).sum()),
        crosscheck_rows=len(cross), crosscheck_disagreements=int((~cross.match).sum()),
        crosscheck_by_date=cross.groupby('date').agg(provider_codes=('provider_present','sum'),
            candidate_codes=('candidate_in_interval','sum'), matches=('match','sum')).reset_index().to_dict('records'),
        daily_first=daily[0], daily_last=daily[-1], source_sha256=sha(Path(__file__)),
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [old_path, directory/'manifest.json', benchmark,
            ROOT/'research/asr_v7_code_lineage.json', ROOT/'research/asr_v7_lifecycle_settlement.json']},
        output_sha256=outputs, original_cohort_codes=len(cohort),
        historical_universe_complete=False, historical_st_complete=False,
        strict_pit_qualified=False, model_retrained=False, metrics_recomputed=False,
        limitations=['Candidate envelope is reconstructed with later-retrieved sources, not contemporaneous publication evidence',
            'Delisting date is not last trading day; conflicting source dates retained, outer envelope is not tradability',
            'Year-end snapshots cannot prove daily membership, ST, suspension or exit-period completeness',
            'No all-market bars/ST/liquidity acquired here; old599 current-cap selected cohort remains biased',
            'New-code historical backfilled bars not automatically stitched to old code',
            'Primary code-change continuity does not certify other issuer events, relistings or names'])
    dump(pub/'historical_universe.json', report)
    print('UNIVERSE', len(intervals), 'candidate codes;', len(daily), 'sessions;', int((~cross.match).sum()), 'snapshot disagreements')
    return report


if __name__ == '__main__': run()
