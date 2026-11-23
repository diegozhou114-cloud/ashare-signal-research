"""Prospective announced-suspension exclusions with original bytes and clocks.

This is an exclusion from scoring, never proof of a fill or a historical PIT
certificate. Semantic claims require an explicit reading review of originals.
"""
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from asr_forward_akshare_v80 import ROOT, checked, committed, read
from asr_forward_v53 import main_board
from asr_quote_eval_v81 import stamp

LOCAL = ZoneInfo('Asia/Shanghai')
PHASE = 'v124-reviewed-current-announced-suspension-exclusions'
BASES = {'EXPLICIT_CLOSED_SESSION_INTERVAL', 'SAME_DAY_AFFIRMATIVE_CONTINUATION'}


def after_close(value, day):
    moment = stamp(value); local = moment.astimezone(LOCAL)
    if local.date().isoformat() != day or local.weekday() >= 5 or local.time() < time(15, 10):
        raise ValueError('Suspension directory/review requires the actual after-close day')
    return moment


def reference_document(reference, inputs, cutoff):
    receipt_path = reference['collection']
    if receipt_path not in inputs or reference['source_file'] not in inputs:
        raise ValueError('Unbound primary source/collection')
    receipt = read(receipt_path); committed(ROOT / receipt_path)
    available = stamp(receipt['collected_at'])
    if available > cutoff:
        raise ValueError('Primary original was unavailable at registration')
    matches = [r for r in receipt['results'] if (r.get('document') or r)['announcement_id'] == reference['announcement_id']]
    if len(matches) != 1 or not matches[0]['ok']:
        raise ValueError('Missing or conflicting original document receipt')
    response = matches[0]['response']
    if (response['http_status'] != 200 or response['file'] != reference['source_file']
        or response['sha256'] != inputs[reference['source_file']]):
        raise ValueError('Original source identity/fingerprint mismatch')
    document = PdfReader(checked(reference['source_file'], inputs[reference['source_file']]))
    page = reference['page']
    if type(page) is not int or not 1 <= page <= len(document.pages):
        raise ValueError('Invalid quoted primary page')
    text = document.pages[page - 1].extract_text() or ''
    start, end, quote = reference['start'], reference['end'], reference['quote']
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
        or text[start:end] != quote or not quote.strip()):
        raise ValueError('Primary quote differs from original PDF')
    source = matches[0].get('document') or matches[0]
    return available, source['url']


def verify_catalog(plan, receipt, inputs):
    """Rebuild the complete directory from retained CNInfo HTTP bytes."""
    files = sorted((ROOT / plan['data_directory'] / 'http').glob('*.json'))
    if not files or len(files) != receipt['http_requests']:
        raise ValueError('Missing primary directory request receipts')
    rows = {}
    for position, file in enumerate(files, 1):
        name = str(file.relative_to(ROOT))
        if name not in inputs:
            raise ValueError('Unbound original directory request')
        wire = read(name)
        data = wire['data']
        if (wire['method'] != 'POST' or wire['url'] != plan['endpoint'] or wire['status'] != 200
            or data['stock'] != plan['task']['symbol'][2:] + ',' + plan['org_id']
            or data['seDate'] != plan['task']['query_start'] + '~' + plan['task']['query_end']
            or int(data['pageNum']) != position or inputs.get(wire['file']) != wire['sha256']):
            raise ValueError('Primary directory wire request/response mismatch')
        body = read(wire['file'])
        if body['totalAnnouncement'] != receipt['total']:
            raise ValueError('Inconsistent primary directory pagination')
        for row in body.get('announcements') or []:
            key = row['announcementId']
            if key in rows or row['secCode'] != plan['task']['symbol'][2:]:
                raise ValueError('Duplicate or wrong-security original directory row')
            rows[key] = row
    if len(rows) != receipt['total']:
        raise ValueError('Truncated primary directory')
    return rows


def required_sessions(manifest_path, spec, symbols, sessions):
    """Only bound, reviewed current-day facts may relax a symbol's latest bar."""
    review = read(manifest_path); committed(ROOT / manifest_path)
    day, cutoff = spec['day'], stamp(spec['registered_at'])
    after_close(spec['registered_at'], day)
    if (review['phase'] != PHASE or review['day'] != day or review.get('historical_pit_certified') is not False
        or not isinstance(review['records'], list) or not review['semantic_review_notes'].strip()):
        raise ValueError('Missing explicit current-day suspension reading review')
    reviewed = after_close(review['reviewed_at'], day)
    if reviewed > cutoff:
        raise ValueError('Suspension review was unavailable at registration')
    if sessions != sorted(set(sessions)) or not sessions or sessions[-1] != day:
        raise ValueError('Suspension policy needs the actual complete benchmark calendar')
    if len(set(symbols)) != len(symbols) or not all(main_board(s) for s in symbols):
        raise ValueError('Invalid original requested pool')
    inputs = review['input_sha256']
    for name, digest in inputs.items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError('Suspension evidence must stay within the repository')
        checked(name, digest)
    required = {}
    for fact in review['records']:
        symbol = fact['symbol']
        if symbol not in symbols or symbol in required or fact['basis'] not in BASES:
            raise ValueError('Duplicate, outside-pool or unsupported suspension fact')
        if fact['semantic_originals_reviewed'] is not True or fact['no_contradictory_status_notice'] is not True:
            raise ValueError('Status semantics require original reading, not title filtering')
        first, through = fact['first_suspended_session'], fact['through_session']
        if first not in sessions or through not in sessions or not first <= day <= through:
            raise ValueError('Primary fact does not cover this signal session')
        position = sessions.index(first)
        if position == 0 or sessions[position - 1] < spec['history_start']:
            raise ValueError('No supported pre-suspension source session')
        protocol, collection = fact['catalog_protocol'], fact['catalog_collection']
        if protocol not in inputs or collection not in inputs:
            raise ValueError('Unbound fresh status catalog')
        plan, receipt = read(protocol), read(collection)
        committed(ROOT / protocol); committed(ROOT / collection)
        if (receipt['protocol_sha256'] != inputs[protocol] or not receipt['directory_complete']
            or receipt['source_stop'] is not None or plan['task']['symbol'] != symbol
            or plan['task']['query_end'] != day):
            raise ValueError('Incomplete/wrong-date primary announcement directory')
        collected = after_close(receipt['collected_at'], day)
        if not collected <= reviewed <= cutoff or (cutoff - collected).total_seconds() > 600:
            raise ValueError('Stale or later-than-registration suspension directory')
        for name, digest in receipt['output_sha256'].items():
            if inputs.get(name) != digest:
                raise ValueError('Catalog original bytes absent from bound review')
        originals = verify_catalog(plan, receipt, inputs)
        catalog_path = plan['data_directory'] + '/catalog.json'
        if catalog_path not in inputs or receipt['output_sha256'].get(catalog_path) != inputs[catalog_path]:
            raise ValueError('Unbound primary catalog original')
        catalog = read(catalog_path)
        if (catalog['symbol'] != symbol or not catalog['directory_complete'] or catalog['error'] is not None
            or catalog['query_start'] != plan['task']['query_start'] or catalog['query_end'] != day):
            raise ValueError('Changed catalog identity/window')
        announcements = {r['announcement_id']:r for r in catalog['rows']}
        if (len(announcements) != len(catalog['rows']) or len(announcements) != receipt['total']
            or sorted(fact['reviewed_announcement_ids']) != sorted(announcements)
            or not fact['primary_refs']):
            raise ValueError('Every returned announcement requires status review')
        for key, item in announcements.items():
            raw = originals[key]
            if (item['symbol'] != symbol or item['announcement_time_ms'] != raw['announcementTime']
                or item['title'] != raw['announcementTitle']
                or item['published_date'] != datetime.fromtimestamp(raw['announcementTime'] / 1000, LOCAL).date().isoformat()
                or item['url'] != 'https://static.cninfo.com.cn/' + raw['adjunctUrl']):
                raise ValueError('Catalog rows differ from original HTTP bytes')
        references = fact['primary_refs']
        available = [reference_document(r, inputs, reviewed) for r in references]
        if any(t > cutoff for t, _ in available):
            raise ValueError('Retrospective primary evidence cannot backdate exclusion')
        anchor = fact['anchor_announcement_id']
        if anchor not in announcements or not any(r['announcement_id'] == anchor for r in references):
            raise ValueError('Status anchor is absent from current complete directory/originals')
        if any(url != announcements[anchor]['url'] for ref, (_, url) in zip(references, available)
               if ref['announcement_id'] == anchor):
            raise ValueError('Primary original URL differs from catalog identity')
        publication = announcements[anchor]['published_date']
        if publication > day or plan['task']['query_start'] > publication:
            raise ValueError('Future or uncovered status publication')
        if fact['basis'] == 'SAME_DAY_AFFIRMATIVE_CONTINUATION' and (publication != day or through != day):
            raise ValueError('Open interval requires an affirmative same-day original')
        required[symbol] = [sessions[position - 1]]
    return required
