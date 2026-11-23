"""Offline announcement leads; coverage is restricted to cached query intervals."""
from collections import Counter
from datetime import date, timedelta
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
DAY = timedelta(days=1)


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT / path).read_text())


def read_csv(path):
    with (ROOT / path).open() as handle:
        return list(csv.DictReader(handle))


def interval_coverage(start, end, intervals):
    """Inclusive clipped union and exact remaining gaps, without extrapolation."""
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    merged = []
    for left, right in sorted((date.fromisoformat(a), date.fromisoformat(b)) for a, b in intervals):
        if right < left:
            raise ValueError('Inverted query interval')
        left, right = max(left, start), min(right, end)
        if left > right:
            continue
        if merged and left <= merged[-1][1] + DAY:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    gaps, cursor = [], start
    for left, right in merged:
        if cursor < left:
            gaps.append([cursor, left - DAY])
        cursor = right + DAY
    if cursor <= end:
        gaps.append([cursor, end])
    encode = lambda pairs: [[a.isoformat(), b.isoformat()] for a, b in pairs]
    return encode(merged), encode(gaps), sum((b - a).days + 1 for a, b in merged)


def matching_rows(target, catalogs, before, after, implementation, related):
    ex = date.fromisoformat(target['ex_date'])
    start, end = (ex - timedelta(days=before)).isoformat(), (ex + timedelta(days=after)).isoformat()
    matches = []
    for manifest, catalog in catalogs:
        if manifest['symbol'] != target['symbol']:
            continue
        for index, row in enumerate(catalog['rows']):
            if row['symbol'] != target['symbol'] or not start <= row['published_date'] <= end:
                continue
            kind = ('IMPLEMENTATION_TITLE' if re.search(implementation, row['title']) else
                    'RELATED_TITLE' if re.search(related, row['title']) else None)
            if kind:
                matches.append(dict(directory_index=manifest['index'], directory_file=manifest['file'],
                    directory_row_index=index, lead_kind=kind, **row))
    return matches


def source_records(value, pointer='', inherited=None):
    """Keep exact metadata pointers; inherit identity only down a record's subtree."""
    inherited = inherited or {}
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from source_records(item, pointer + '/' + str(index), inherited)
    elif isinstance(value, dict):
        context = dict(inherited)
        for key in ['symbol', 'announcement_id', 'url']:
            if value.get(key):
                context[key] = str(value[key])
        for file_key, hash_key in [('file', 'sha256'), ('source_file', 'source_sha256'),
                                   ('effective_source_file', 'effective_source_sha256')]:
            if value.get(file_key) and value.get(hash_key):
                yield dict(context, pointer=pointer, file_key=file_key,
                           file=value[file_key], sha256=value[hash_key])
        for key, item in value.items():
            token = key.replace('~', '~0').replace('/', '~1')
            yield from source_records(item, pointer + '/' + token, context)


def source_identity_matches(lead, source):
    if source.get('symbol') and source['symbol'] != lead['symbol']:
        return False
    if source.get('announcement_id'):
        return source['announcement_id'] == lead['announcement_id']
    return bool(source.get('url') and source['url'] == lead['url'])


def write_json(path, value):
    with path.open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def write_csv(path, rows, fields):
    with path.open('x', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def run(protocol):
    spec = load(protocol)
    for name, expected in spec['input_sha256'].items():
        assert digest(name) == expected, name
    targets = read_csv(spec['targets'])
    previous = read_csv(spec['previous_coverage'])
    assert len(targets) == len(previous) == 17
    catalogs = [(m, load(m['file'])) for m in load(spec['directory_manifest'])]
    for manifest, catalog in catalogs:
        assert manifest['directory_complete'] is True and catalog['directory_complete'] is True
        for key in ['symbol', 'query_start', 'query_end', 'total', 'scope']:
            assert manifest[key] == catalog[key], (manifest['index'], key)
        assert len(catalog['rows']) == manifest['unique_rows']
        assert all(r['symbol'] == manifest['symbol'] and
                   manifest['query_start'] <= r['published_date'] <= manifest['query_end']
                   for r in catalog['rows'])
    inventory = []
    for name in spec['source_metadata']:
        obj = read_csv(name) if name.endswith('.csv') else load(name)
        inventory.extend(dict(r, metadata_file=name) for r in source_records(obj))
    coverage, leads, links = [], [], []
    checked_sources = {}
    for index, target in enumerate(targets):
        assert all(previous[index][key] == val for key, val in target.items())
        ex = date.fromisoformat(target['ex_date'])
        start = (ex - timedelta(days=spec['window_before_calendar_days'])).isoformat()
        end = (ex + timedelta(days=spec['window_after_calendar_days'])).isoformat()
        same = [(m, c) for m, c in catalogs if m['symbol'] == target['symbol']]
        covered, gaps, days = interval_coverage(start, end, [(m['query_start'], m['query_end']) for m, _ in same])
        matched = matching_rows(target, catalogs, spec['window_before_calendar_days'],
            spec['window_after_calendar_days'], spec['implementation_pattern'], spec['related_pattern'])
        for row in matched:
            leads.append(dict(target_index=index, **row))
        by_id = {}
        for row in matched:
            by_id.setdefault(row['announcement_id'], []).append(row)
        target_links = []
        for announcement_id, variants in by_id.items():
            for source in inventory:
                if not any(source_identity_matches(row, source) for row in variants):
                    continue
                name = source['file']
                path = ROOT / name
                if not path.is_file() and not Path(name).parent.parts:
                    path = (ROOT / source['metadata_file']).parent / name
                if not path.is_file():
                    state, actual, resolved = 'FILE_MISSING', None, str(path.relative_to(ROOT))
                else:
                    resolved = str(path.relative_to(ROOT))
                    if resolved not in checked_sources:
                        with path.open('rb') as handle:
                            is_pdf = handle.read(5) == b'%PDF-'
                        checked_sources[resolved] = digest(resolved), is_pdf
                    actual, is_pdf = checked_sources[resolved]
                    state = ('HASH_MISMATCH' if actual != source['sha256'] else
                             'HASH_MATCHED_PDF_NOT_SOURCE_REVIEWED' if is_pdf else 'HASH_MATCHED_NON_PDF')
                target_links.append(dict(target_index=index, symbol=target['symbol'],
                    announcement_id=announcement_id, **{'source': source},
                    resolved_file=resolved, actual_sha256=actual, state=state,
                    source_issuer_verified=False, exact_event_verified=False))
        links.extend(target_links)
        cached = {r['announcement_id'] for r in target_links if r['state'] == 'HASH_MATCHED_PDF_NOT_SOURCE_REVIEWED'}
        coverage.append(dict(target, target_index=index,
            source_review_state_v72=previous[index]['source_review_state'],
            window_start=start, window_end=end, window_calendar_days=(date.fromisoformat(end)-date.fromisoformat(start)).days+1,
            same_issuer_directories=len(same), covered_calendar_days=days,
            covered_intervals=json.dumps(covered), uncovered_intervals=json.dumps(gaps),
            full_window_directory_covered=not gaps, candidate_ex_day_directory_covered=any(a <= target['ex_date'] <= b for a,b in covered),
            title_lead_occurrences=len(matched), unique_title_leads=len(by_id),
            implementation_title_leads=len({r['announcement_id'] for r in matched if r['lead_kind']=='IMPLEMENTATION_TITLE'}),
            leads_with_cached_pdf=len(cached), exact_event_terms_newly_verified=False,
            complete_period_rights_verified=False, account_replay_eligible=False))
    out = ROOT / spec['output']
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out/'coverage.csv', coverage, list(coverage[0]))
    fields = ['target_index','directory_index','directory_file','directory_row_index','lead_kind','symbol',
              'exact_date','announcement_id','announcement_time_ms','published_date','title','url']
    write_csv(out/'directory_leads.csv', leads, fields)
    write_json(out/'cached_source_links.json', links)
    summary = dict(status='OFFLINE_DIRECTORY_LEADS_ONLY', target_events=len(targets),
        original_legs=len({t['original_row_index'] for t in targets}),
        directory_files=len(catalogs), directory_row_occurrences=sum(len(c['rows']) for _,c in catalogs),
        source_metadata_files=len(spec['source_metadata']), source_metadata_records=len(inventory),
        full_window_covered_candidates=sum(r['full_window_directory_covered'] for r in coverage),
        candidate_ex_day_covered=sum(r['candidate_ex_day_directory_covered'] for r in coverage),
        title_lead_occurrences=len(leads), unique_target_announcement_pairs=len({(r['target_index'],r['announcement_id']) for r in leads}),
        unique_announcements=len({r['announcement_id'] for r in leads}),
        candidates_with_leads=[r['target_index'] for r in coverage if r['unique_title_leads']],
        candidates_with_cached_pdf=[r['target_index'] for r in coverage if r['leads_with_cached_pdf']],
        source_link_states=dict(Counter(r['state'] for r in links)),
        complete_period_rights_verified=0, newly_verified_event_terms=0,
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={n:digest(out/n) for n in ['coverage.csv','directory_leads.csv','cached_source_links.json']})
    write_json(out/'summary.json', summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
