"""Primary-backed event identities; frozen account windows, never a PnL replay."""
from decimal import Decimal
import gzip
import json
import re

import pandas as pd
import pymupdf

from asr_collect_actions_v13 import DATA, PUB, SPEC, checked_spec
from asr_reference_ingest import ROOT, dump, sha
from asr_replay_v8 import OLD, SPEC as MARKET_SPEC, calendar
from asr_settlement_v9 import holding_exposures

REVIEW = ROOT/'research/asr_v13_reviewed_actions.json'


def verify_review(review):
    """Byte/text checks support, but do not replace, the recorded human page review."""
    spec = checked_spec()
    expected = {(x['symbol'], x['original_factor_event_date']) for x in spec['missing_events']}
    actual = [(x['symbol'], x['factor_observed_date']) for x in review['identities']]
    if len(actual) != len(expected) or set(actual) != expected:
        raise ValueError('Reviewed identity scope differs from preregistration')
    targets = {(e['symbol'], e['ex_date'], e['announcement_id']) for e in spec['primary_term_events']}
    terms = [(e['symbol'], e['ex_date'], e['source']['announcement_id']) for e in review['terms']]
    if len(terms) != len(targets) or set(terms) != targets:
        raise ValueError('Reviewed terms scope differs from preregistration')
    docs, text = {}, {}
    visuals = {(v['announcement_id'], v['page']): v for v in review['visual_review']}
    if len(visuals) != len(review['visual_review']):
        raise ValueError('Duplicate visual evidence')
    for source in review['sources']:
        ident = source['announcement_id']
        if ident in docs or sha(ROOT/source['file']) != source['sha256']:
            raise ValueError('Duplicate or changed primary source')
        docs[ident] = source
        with pymupdf.open(ROOT/source['file']) as pdf:
            text[ident] = [re.sub(r'\s+', '', p.get_text()) for p in pdf]
        if source['symbol'][2:] not in ''.join(text[ident]):
            raise ValueError('Primary issuer code absent')
        for page in source['reviewed_pages']:
            visual = visuals[(ident, page)]
            if sha(ROOT/visual['file']) != visual['sha256']:
                raise ValueError('Changed visual page')
    for event in review['identities']+review['terms']+review['rights_contracts']+[review['correction']]:
        sources = event.get('sources', [event.get('source')])
        for source in sources:
            if source != {k: docs[source['announcement_id']][k] for k in source} or source['symbol'] != event['symbol']:
                raise ValueError('Event/primary issuer mismatch')
        for proof in event['proofs']:
            ident = proof['announcement_id']
            if ident not in {s['announcement_id'] for s in sources}:
                raise ValueError('Quotation attached to unrelated source')
            if any(page not in docs[ident]['reviewed_pages'] for page in proof['pages']):
                raise ValueError('Quotation page not visually reviewed')
            if not proof['quote'] or proof['quote'] not in ''.join(text[ident][p-1] for p in proof['pages']):
                raise ValueError('Primary quotation mismatch')
    for event in review['identities']:
        if not event['identity_primary_verified'] or event['full_action_verified']:
            raise ValueError('Identity evidence is not complete action evidence')
        if not event['sources'][0]['published_date'] <= event['record_date'] < event['ex_date'] <= event['factor_observed_date']:
            raise ValueError('Invalid identity clock')
        for field in ['record_date', 'ex_date']:
            if not date_supported(event, field):
                raise ValueError('Identity date differs from quotation')
    for event in review['terms']:
        validate_terms(event)
    rights = [e for e in review['identities'] if e['action_type'] == 'rights_issue']
    if {(e['symbol'], e['ex_date']) for e in rights} != {(e['symbol'], e['ex_date']) for e in review['rights_contracts']}:
        raise ValueError('Missing rights contracts')
    for event in review['rights_contracts']:
        if (not event['subscription_is_voluntary'] or event['automatic_free_share_creation'] or
                event['account_subscription_receipt_verified'] or event['new_share_listing_date'] is not None):
            raise ValueError('Public rights terms cannot prove account allocation/listing')
        if not event['record_date'] < event['payment_start'] <= event['payment_end'] < event['ex_date']:
            raise ValueError('Invalid rights payment clock')
        if not all(date_supported(event, f) for f in ['payment_start', 'payment_end']):
            raise ValueError('Rights payment dates lack quotation')
    return dict(documents=len(docs), visual_pages=len(visuals),
        quotations=sum(len(e['proofs']) for e in review['identities']+review['terms']+review['rights_contracts']+[review['correction']]))


def date_supported(event, field):
    day = pd.Timestamp(event[field])
    pattern = rf'{day.year}(?:年|/|\.)0?{day.month}(?:月|/|\.)0?{day.day}(?:日|(?=\D|$))'
    return any(re.search(pattern, p['quote']) for p in event['proofs'] if p['field'] == field)


def validate_terms(event):
    if not event['source']['published_date'] <= event['record_date'] < event['ex_date']:
        raise ValueError('Invalid term announcement clock')
    for field in ['cash', 'bonus', 'transfer']:
        per10 = Decimal(event[field+'_per10']);per_share = Decimal(event[field+'_per_share'])
        if not per10.is_finite() or per10 < 0 or per10/10 != per_share:
            raise ValueError('Invalid per10/per-share conversion')
    scheme = ''.join(p['quote'] for p in event['proofs'] if p['field'] == 'distribution_scheme')
    ten = re.findall(r'每10股(?:(?!每10股|[；。]).){0,100}?派(?:发)?(?:现金(?:红利|股利)?)?(?:人民币)?([0-9]+(?:\.[0-9]+)?)元', scheme)
    one = re.findall(r'每股(?:派发|派)?现金红利(?:人民币)?([0-9]+(?:\.[0-9]+)?)元', scheme)
    gross = Decimal(ten[0])/10 if ten else Decimal(one[0]) if one else Decimal(0)
    if gross != Decimal(event['cash_per_share']):
        raise ValueError('Gross cash differs from reviewed scheme')
    for field, pattern in [('bonus', r'送(?:红股|股)?'), ('transfer', r'转增')]:
        quotes = ''.join(p['quote'] for p in event['proofs'] if p['field'] == field+'_per10')
        values = re.findall(pattern+r'([0-9]+(?:\.[0-9]+)?)股', quotes)
        if (Decimal(event[field+'_per10']) > 0 or values) and (
                not values or Decimal(values[0]) != Decimal(event[field+'_per10'])):
            raise ValueError('Stock distribution differs from reviewed scheme')
    for field in ['pay_date', 'new_share_listing_date']:
        if event[field] is not None and (event[field] < event['ex_date'] or not date_supported(event, field)):
            raise ValueError('Payment/listing clock lacks quotation')
    if event['share_class'] != 'A' or event['full_action_verified'] or event['account_payment_receipt_verified']:
        raise ValueError('Unsupported share class/verification promotion')
    if event.get('excluded_b_share_pay_date') is not None and event['pay_date'] == event['excluded_b_share_pay_date']:
        raise ValueError('A-share payment cannot use excluded B-share clock')
    reference = event.get('reference_cash_per_share')
    if reference is not None:
        quotes = ''.join(p['quote'] for p in event['proofs'] if p['field'] == 'reference_cash_per_share')
        if not re.search(r'(?<![\d.])'+re.escape(reference)+r'(?![\d.])', quotes):
            raise ValueError('Reference cash differs from quotation')
    if Decimal(event['cash_per_share']) > 0 and event['pay_date'] is None:
        raise ValueError('Cash terms missing payment clock')


def identity_evidence(event, bars, status, factors, sessions):
    """A missing price bar alone never proves suspension or an action date."""
    symbol, observed, ex = event['symbol'], event['factor_observed_date'], event['ex_date']
    b = bars.sort_values('date').copy();b['date'] = pd.to_datetime(b.date)
    if b.date.duplicated().any():
        raise ValueError('Duplicate source bar')
    ids = b.index[b.date.eq(pd.Timestamp(observed))]
    if len(ids) != 1:
        raise ValueError('Observation bar missing/ambiguous')
    position = b.index.get_loc(ids[0])
    if position == 0:
        raise ValueError('Observation has no preceding bar')
    previous, current = b.iloc[position-1], b.iloc[position]
    prev = str(previous.date.date())
    if not prev < ex <= observed or abs(current.adjust_factor/previous.adjust_factor-1) <= 1e-5:
        raise ValueError('No matching factor transition interval')
    required = pd.DatetimeIndex(sessions)[(sessions >= previous.date) & (sessions <= current.date)].strftime('%Y-%m-%d').tolist()
    if not required or required[0] != prev or required[-1] != observed:
        raise ValueError('Calendar does not span observation interval')
    s = status.copy()
    if s.date.duplicated().any() or set(s.code) != {symbol[:2]+'.'+symbol[2:]}:
        raise ValueError('Ambiguous/wrong issuer status')
    s = s.set_index('date').reindex(required)
    if s.tradestatus.isna().any() or s.tradestatus.iloc[0] != '1' or s.tradestatus.iloc[-1] != '1':
        raise ValueError('Status gap/endpoints not verified')
    if not s.tradestatus.iloc[1:-1].eq('0').all():
        raise ValueError('Missing price bars not entirely suspended')
    f = factors[(factors.dividOperateDate > prev) & (factors.dividOperateDate <= observed)]
    if len(f) != 1 or f.dividOperateDate.iloc[0] != ex or f.code.iloc[0] != symbol[:2]+'.'+symbol[2:]:
        raise ValueError('Source factor effective date ambiguous or mismatched')
    return dict(symbol=symbol, factor_observed_date=observed, previous_bar_date=prev,
        actual_ex_date=ex, record_date=event['record_date'], action_type=event['action_type'],
        suspended_sessions=len(required)-2, all_interior_sessions_explicitly_suspended=True,
        provider_factor_effective_date=ex, factor_dates_in_interval=len(f),
        dates_shifted=observed != ex, calendar_sessions=len(required))


def canonicalize(catalog, identities):
    """Aliases map to a single issuer/ex-date; prior primary verification is preserved."""
    if catalog.duplicated(['symbol', 'ex_date']).any():
        raise ValueError('Duplicate input event key')
    base = {(r['symbol'], r['ex_date']): r for r in catalog.where(catalog.notna(), None).to_dict('records')}
    for row in base.values():
        row.update(factor_observed_dates=row['ex_date'] if row['factor_change_observed'] else '',
            identity_alias_dates='', identity_primary_verified_v13=False, primary_terms_reviewed_v13=False,
            action_type_v13='unknown', primary_identity_ids_v13='')
    seen = set();changes = []
    for event in identities:
        old_key = (event['symbol'], event['factor_observed_date']);key = (event['symbol'], event['ex_date'])
        if old_key in seen or old_key not in base:
            raise ValueError('Unknown/repeated original event alias')
        seen.add(old_key)
        original = base[old_key]
        if original['record_date'] is not None or original['primary_event_verified']:
            raise ValueError('Remap only preregistered unresolved factor identities')
        merged = old_key != key and key in base
        row = dict(base[key]) if key in base else dict(original, ex_date=key[1], factor_change_observed=False)
        if row['record_date'] is not None and row['record_date'] != event['record_date']:
            raise ValueError('Primary record date conflict must remain unresolved')
        row.update(record_date=event['record_date'], identity_primary_verified_v13=True,
            action_type_v13=event['action_type'], primary_identity_ids_v13='|'.join(s['announcement_id'] for s in event['sources']))
        row['factor_observed_dates'] = '|'.join(sorted(set(filter(None, (row['factor_observed_dates']+'|'+event['factor_observed_date']).split('|')))))
        row['identity_alias_dates'] = event['factor_observed_date'] if old_key != key else ''
        row['issues'] = '|'.join(sorted(set(filter(None, str(row.get('issues') or '').split('|')))-{'record_date_unknown'}))
        if old_key != key:
            del base[old_key]
        base[key] = row
        changes.append(dict(symbol=key[0],factor_observed_date=old_key[1],ex_date=key[1],
            record_date=event['record_date'],action_type=event['action_type'],merged_existing_event=merged))
    return pd.DataFrame([base[k] for k in sorted(base)]), pd.DataFrame(changes)


def term_gate(event):
    """Catalog terms are not automatically executable events or custody receipts."""
    validate_terms(event)
    reasons = []
    if event['ex_date'] < '2015-09-08':
        reasons.append('pre2015_initial_withholding_not_implemented')
    if Decimal(event['bonus_per_share']) or Decimal(event['transfer_per_share']):
        reasons.append('bonus_transfer_tax_allocation_clock_not_implemented')
    if event['tax_conflict']:
        reasons.append('primary_tax_statement_conflict')
    return dict(symbol=event['symbol'],ex_date=event['ex_date'],announcement_id=event['source']['announcement_id'],
        existing_cash_only_ledger_type_scope=not reasons, blockers='|'.join(reasons),
        continuous_account_qualified=False,account_payment_receipt_verified=False)


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());verified = verify_review(review)
    sessions = calendar()
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    raw_inputs = {};evidence = []
    for event in review['identities']:
        item = next(r for r in manifest['results'] if r['symbol'] == event['symbol'])
        sources = {'bars': item['bars']}
        for kind in ['status', 'factors']:
            found = [r for r in item['receipts'] if r['file'].endswith('/'+kind+'.json.gz')]
            if len(found) != 1:
                raise ValueError('Missing/ambiguous source '+kind)
            sources[kind] = found[0]
        loaded = {}
        for kind, receipt in sources.items():
            path = ROOT/'data_research/asr_v8'/receipt['file']
            if sha(path) != receipt['sha256']:
                raise ValueError('Changed raw identity source')
            raw_inputs[str(path.relative_to(ROOT))] = receipt['sha256']
            if kind == 'bars':
                loaded[kind] = pd.read_parquet(path)
            else:
                value = json.loads(gzip.decompress(path.read_bytes()))
                loaded[kind] = pd.DataFrame(value['rows'], columns=value['fields'])
        evidence.append(identity_evidence(event, **loaded, sessions=sessions))
    for path in [OLD/'bars/sh000300.csv', OLD/'manifest.json', MARKET_SPEC]:
        raw_inputs[str(path.relative_to(ROOT))] = sha(path)
    old = pd.read_csv(ROOT/'data_research/asr_v12/supplemented_event_catalog.csv')
    catalog, aliases = canonicalize(old, review['identities'])
    for event in review['terms']:
        mask = catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])
        if mask.sum() != 1:
            raise ValueError('Term key absent/ambiguous')
        catalog.loc[mask, 'primary_terms_reviewed_v13'] = True
    prior = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    for name, digest in prior['all_output_sha256'].items():
        if sha(ROOT/'data_research/asr_v11'/name) != digest:
            raise ValueError('Changed frozen v11 account output')
    parts = []
    for account in prior['runs']:
        batches = pd.read_csv(ROOT/'data_research/asr_v11'/(account['id']+'__batches.csv'))
        part = holding_exposures(catalog, batches, pd.Timestamp(spec['evidence_cutoff']))
        part['account'] = account['id'];parts.append(part)
    exposed = pd.concat(parts, ignore_index=True)
    if exposed.duplicated(['account', 'batch_id', 'symbol', 'ex_date']).any():
        raise ValueError('Canonical entitlement counted twice')
    unique = exposed.drop_duplicates(['symbol', 'ex_date']).sort_values(['ex_date', 'symbol'])
    before = pd.read_csv(ROOT/'data_research/asr_v12/holding_event_exposures.csv')
    columns = ['account','batch_id','symbol','ex_date']
    remapped_before = before[columns].copy()
    for event in review['identities']:
        mask = remapped_before.symbol.eq(event['symbol']) & remapped_before.ex_date.eq(event['factor_observed_date'])
        remapped_before.loc[mask,'ex_date'] = event['ex_date']
    duplicate_alias_rows = int(remapped_before.duplicated(columns).sum())
    delta = remapped_before.drop_duplicates().merge(exposed[columns], on=columns, how='outer', indicator=True)
    DATA.mkdir(exist_ok=True);PUB.mkdir(parents=True,exist_ok=True)
    outputs = {DATA/'canonical_event_catalog.csv': catalog, DATA/'holding_event_exposures.csv': exposed,
        PUB/'event_priority.csv': unique, PUB/'identity_resolution.csv': aliases,
        PUB/'suspension_factor_checks.csv': pd.DataFrame(evidence), PUB/'exposure_changes.csv': delta,
        PUB/'term_scope_gates.csv': pd.DataFrame([term_gate(e) for e in review['terms']])}
    for path, frame in outputs.items():frame.to_csv(path,index=False)
    dump(PUB/'raw_identity_inputs.json',raw_inputs)
    result = dict(name='asr',phase='v13',status='PAPER_ONLY_BLOCKED',preregistration_commit='bddfa1d',
        spec_sha256=sha(SPEC),review_sha256=sha(REVIEW),**verified,identities_checked=len(evidence),
        shifted_factor_observations=sum(e['dates_shifted'] for e in evidence),
        rights_issues=sum(e['action_type']=='rights_issue' for e in evidence),
        merged_catalog_aliases=int(aliases.merged_existing_event.sum()),
        catalog_events_before=len(old),catalog_events_after=len(catalog),
        accounts=len(parts),observed_events_before=before.drop_duplicates(['symbol','ex_date']).shape[0],
        observed_events_after=len(unique),exposure_rows_before=len(before),exposure_rows_after=len(exposed),
        duplicate_alias_exposure_rows_removed=duplicate_alias_rows,
        membership_added_after_alias_remap=int(delta._merge.eq('right_only').sum()),
        membership_removed_after_alias_remap=int(delta._merge.eq('left_only').sum()),
        missing_observed_record_dates=int(unique.record_date.isna().sum()),
        fully_verified_observed_actions=int(unique.primary_event_verified.sum()),
        primary_terms_reviewed=len(review['terms']),primary_terms_observed=int(unique.primary_terms_reviewed_v13.sum()),
        cash_only_ledger_type_scope_events=sum(term_gate(e)['existing_cash_only_ledger_type_scope'] for e in review['terms']),
        new_continuous_account_replay=False,model_retrained=False,factors_changed=False,
        qualified_win_rate=None,win_rate_improvement_proven=False,live_trading_approved=False,
        complete_action_coverage=False,strict_pit_complete=False,original_overdue_batches_closed=0,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in list(outputs)+[PUB/'raw_identity_inputs.json']})
    dump(PUB/'action_identity.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='output_sha256'},ensure_ascii=False,indent=2))
    return result


if __name__ == '__main__':
    run()
