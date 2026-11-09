"""Reconcile provider record-date candidates against every frozen v11 account."""
import json
import re

import pandas as pd

from asr_collect_evidence_v12 import DATA, PUB, SPEC, checked_spec
from asr_reference_ingest import ROOT, dump, sha
from asr_settlement_v9 import holding_exposures


def action_rows(source, cutoff):
    result = []
    for item in source:
        if not item['ok']:
            continue
        for i, row in enumerate(item['source_rows']):
            ex = row.get('F020D')
            if not ex or not '2013-01-01' <= ex <= cutoff:
                continue
            result.append(dict(symbol=item['symbol'], ex_date=ex, record_date=row.get('F018D'),
                announcement_date=row.get('F006D'), pay_date=row.get('F023D'), cash_per10=row.get('F012N'),
                bonus_per10=row.get('F010N'), transfer_per10=row.get('F011N'), source_row=i,
                receipt_sha256=item['receipt_sha256'], receipt_file=item['receipt_file']))
    return pd.DataFrame(result, columns=['symbol', 'ex_date', 'record_date', 'announcement_date',
        'pay_date', 'cash_per10', 'bonus_per10', 'transfer_per10', 'source_row', 'receipt_sha256', 'receipt_file'])


def supplement_catalog(old, candidates):
    old = old.copy().where(old.notna(), None)
    if old.duplicated(['symbol', 'ex_date']).any():
        raise ValueError('Duplicate frozen event key')
    base = {(r['symbol'], r['ex_date']): r for r in old.to_dict('records')}
    grouped = {k: g for k, g in candidates.groupby(['symbol', 'ex_date'])}
    result = []
    for key in sorted(set(base) | set(grouped)):
        row = dict(base[key]) if key in base else dict(symbol=key[0], ex_date=key[1], record_date=None,
            factor_change_observed=False, candidate_rows=0, primary_event_verified=False,
            primary_event_id='', candidate_ids='', issues='primary_event_not_verified', record_date_conflict=False)
        g = grouped.get(key, pd.DataFrame(columns=candidates.columns))
        dates = set(g.record_date.dropna())
        if row['record_date']:
            dates.add(row['record_date'])
        invalid = any(pd.isna(pd.to_datetime(d, errors='coerce')) or d >= key[1] for d in dates)
        conflict = bool(row.get('record_date_conflict')) or len(dates) > 1 or invalid
        if not row['primary_event_verified']:
            row['record_date'] = next(iter(dates)) if len(dates) == 1 and not conflict else None
        row['record_date_conflict'] = conflict
        row['v12_candidate_rows'] = len(g)
        row['v12_receipt_sha256'] = '|'.join(sorted(set(g.receipt_sha256)))
        issues = set(filter(None, str(row.get('issues') or '').split('|')))
        issues.discard('record_date_unknown')
        if row['record_date'] is None:
            issues.add('record_date_unknown')
        if conflict:
            issues.add('record_date_conflict')
        row['issues'] = '|'.join(sorted(issues))
        result.append(row)
    return pd.DataFrame(result)


def recompute_exposures(catalog, accounts, cutoff):
    parts = []
    for account, batches in accounts.items():
        part = holding_exposures(catalog, batches, pd.Timestamp(cutoff))
        part['account'] = account
        parts.append(part)
    all_rows = pd.concat(parts, ignore_index=True)
    unique = all_rows.drop_duplicates(['symbol', 'ex_date']).sort_values(['ex_date', 'symbol'])
    return all_rows, unique


def apply_reviewed_dates(catalog, reviewed):
    """Date evidence is narrower than full action, tax, allocation or payment proof."""
    catalog = catalog.copy()
    catalog['record_date_primary_verified_v12'] = False
    catalog['v12_record_date_primary_id'] = ''
    seen = set()
    for event in reviewed:
        key = (event['symbol'], event['ex_date'])
        if key in seen:
            raise ValueError('Duplicate reviewed date')
        seen.add(key)
        if not event['announcement_date'] <= event['record_date'] < event['ex_date']:
            raise ValueError('Invalid primary date clock')
        mask = catalog.symbol.eq(key[0]) & catalog.ex_date.eq(key[1])
        if mask.sum() != 1:
            raise ValueError('Primary date must match exactly one issuer/event')
        old = catalog.loc[mask, 'record_date'].iloc[0]
        if pd.notna(old) and old != event['record_date']:
            catalog.loc[mask, 'record_date_conflict'] = True
        catalog.loc[mask, 'record_date'] = event['record_date']
        catalog.loc[mask, 'record_date_primary_verified_v12'] = True
        catalog.loc[mask, 'v12_record_date_primary_id'] = event['announcement_id']
        catalog.loc[mask, 'issues'] = catalog.loc[mask, 'issues'].map(
            lambda s: '|'.join(x for x in str(s).split('|') if x != 'record_date_unknown'))
    return catalog


def verify_reviewed_dates(events):
    from pypdf import PdfReader
    for event in events:
        path = ROOT/event['file']
        if sha(path) != event['sha256']:
            raise ValueError('Changed primary PDF')
        pages = [re.sub(r'\s+', '', p.extract_text() or '') for p in PdfReader(path).pages]
        if event['symbol'][2:] not in ''.join(pages):
            raise ValueError('Primary PDF issuer code absent')
        for proof in event['proofs']:
            text = ''.join(pages[i-1] for i in proof['pages'])
            if proof['quote_normalized_whitespace'] not in text or proof['date_token'] not in proof['quote_normalized_whitespace']:
                raise ValueError('Primary date quotation mismatch')
            day = pd.Timestamp(event[proof['field']])
            token = (f'{day.year}/{day.month}/{day.day}' if proof['format'] == 'slash' else
                     f'{day.year}年{day.month}月{day.day}日')
            if token != proof['date_token']:
                raise ValueError('Primary date token differs from event')
        if {p['field'] for p in event['proofs']} != {'record_date', 'ex_date'}:
            raise ValueError('Both record and ex-date require primary proof')
        for visual in event['visual_review']:
            if sha(ROOT/visual['file']) != visual['sha256']:
                raise ValueError('Changed visual review page')


def run():
    spec = checked_spec()
    source = json.loads((DATA/'action_candidates.json').read_text())
    if [x['symbol'] for x in source] != spec['action_symbols']:
        raise ValueError('Incomplete registered symbol collection')
    for x in source:
        if x['ok'] and sha(ROOT/x['receipt_file']) != x['receipt_sha256']:
            raise ValueError('Changed candidate receipt')
    old = pd.read_csv(ROOT/'data_research/asr_v10/supplemented_event_catalog.csv')
    candidates = action_rows(source, spec['evidence_cutoff'])
    catalog = supplement_catalog(old, candidates)
    # v11 carries six additional reviewed events as an overlay, not in v10's
    # provider catalog. Preserve the identical exact-key evidence here as well.
    v11_spec = json.loads((ROOT/'research/asr_v11_validation.json').read_text())
    reviewed_path = 'reports_v3/asr_v10/reviewed_event_priority.csv'
    if sha(ROOT/reviewed_path) != v11_spec['inputs_sha256'][reviewed_path]:
        raise ValueError('Changed prior primary overlay')
    reviewed = pd.read_csv(ROOT/reviewed_path)
    primary_keys = set(zip(reviewed.loc[reviewed.primary_event_verified, 'symbol'],
                           reviewed.loc[reviewed.primary_event_verified, 'ex_date']))
    catalog.loc[[k in primary_keys for k in zip(catalog.symbol, catalog.ex_date)], 'primary_event_verified'] = True
    original_missing_keys = {(e['symbol'], e['ex_date']) for e in spec['missing_record_events']}
    provider_resolved = sum(pd.notna(r.record_date) for r in catalog.itertuples()
                            if (r.symbol, r.ex_date) in original_missing_keys)
    date_path = ROOT/'research/asr_v12_reviewed_record_dates.json'
    dates = json.loads(date_path.read_text())['events'] if date_path.exists() else []
    verify_reviewed_dates(dates)
    catalog = apply_reviewed_dates(catalog, dates)
    summary = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    for name, digest in summary['all_output_sha256'].items():
        if sha(ROOT/'data_research/asr_v11'/name) != digest:
            raise ValueError('Changed frozen v11 output: '+name)
    accounts = {r['id']: pd.read_csv(ROOT/'data_research/asr_v11'/(r['id']+'__batches.csv')) for r in summary['runs']}
    exposed, unique = recompute_exposures(catalog, accounts, spec['evidence_cutoff'])
    before = pd.read_csv(ROOT/'reports_v3/asr_v11/new_account_event_priority.csv')
    prior_missing = before[before.record_date.isna()][['symbol', 'ex_date']]
    resolution = prior_missing.merge(catalog[['symbol', 'ex_date', 'record_date', 'record_date_conflict']],
                                    on=['symbol', 'ex_date'], how='left', validate='one_to_one')
    resolution = resolution.merge(unique[['symbol', 'ex_date']].assign(still_observed_exposure=True),
        on=['symbol', 'ex_date'], how='left', validate='one_to_one')
    resolution['still_observed_exposure'] = resolution.still_observed_exposure.eq(True)
    delta = before[['symbol', 'ex_date']].merge(unique[['symbol', 'ex_date']],
        on=['symbol', 'ex_date'], how='outer', indicator=True)
    PUB.mkdir(parents=True, exist_ok=True)
    outputs = {DATA/'action_candidates_flat.csv': candidates, DATA/'supplemented_event_catalog.csv': catalog,
        DATA/'holding_event_exposures.csv': exposed, PUB/'event_priority.csv': unique,
        PUB/'prior_missing_record_resolution.csv': resolution, PUB/'exposure_identity_changes.csv': delta}
    for path, frame in outputs.items():
        frame.to_csv(path, index=False)
    result = dict(name='asr', phase='v12', status='PARTIAL_PROVIDER_DATES_NOT_COMPLETE_PRIMARY_SETTLEMENT',
        spec_sha256=sha(SPEC), source_sha256=sha(ROOT/'asr_evidence_v12.py'), accounts=len(accounts),
        queried_symbols=len(source), nonempty=sum(bool(x.get('source_rows')) for x in source),
        empty_symbols=[x['symbol'] for x in source if x['ok'] and not x['source_rows']],
        failed_symbols=[x['symbol'] for x in source if not x['ok']], new_candidate_rows=len(candidates),
        prior_observed_events=len(before), prior_missing_record_events=len(prior_missing),
        prior_missing_provider_date_known=provider_resolved,
        prior_missing_additional_primary_date_known=int(resolution.record_date.notna().sum())-provider_resolved,
        prior_missing_now_date_known=int(resolution.record_date.notna().sum()),
        prior_missing_still_unknown=int(resolution.record_date.isna().sum()),
        prior_missing_no_longer_exposed=int((~resolution.still_observed_exposure).sum()),
        observed_event_count=len(unique), exposure_rows=len(exposed),
        exposed_events_missing_record=int(unique.record_date.isna().sum()),
        primary_verified_observed_events=int(unique.primary_event_verified.sum()),
        new_primary_record_date_events=int(unique.record_date_primary_verified_v12.sum()),
        record_date_conflicts=int(unique.record_date_conflict.sum()),
        added_exposure_event_ids=int(delta._merge.eq('right_only').sum()),
        removed_exposure_event_ids=int(delta._merge.eq('left_only').sum()),
        complete_action_coverage=False, strict_pit_complete=False, qualified_win_rate=None,
        actual_recovery_verified=False, model_retrained=False, live_trading_approved=False,
        input_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                      [DATA/'action_candidates.json']+([date_path] if date_path.exists() else [])},
        output_sha256={str(p.relative_to(ROOT)): sha(p) for p in outputs})
    dump(PUB/'action_supplement.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == '__main__':
    run()
