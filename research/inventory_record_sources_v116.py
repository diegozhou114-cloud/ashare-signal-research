"""Inventory all current record-date gaps against frozen local metadata only."""
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(name): return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
def read(name): return json.loads((ROOT / name).read_text())


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in spec['frozen_sha256'].items(): assert sha(name) == digest, name
    output = ROOT / spec['output_directory']
    output.mkdir(parents=True, exist_ok=False)
    gaps = pd.read_csv(ROOT / spec['interruption_queue']).fillna('')
    gaps = gaps[gaps.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date', 'symbol'])
    assert len(gaps) == spec['expected_record_date_gaps']
    leads, source_hashes = [], {}
    for metadata in spec['metadata_files']:
        documents = read(metadata)
        assert isinstance(documents, list), metadata
        for index, doc in enumerate(documents):
            symbol, published, title = doc.get('symbol'), doc.get('published_date'), doc.get('title', '')
            if not symbol or not published or not re.search(spec['implementation_title_pattern'], title): continue
            published = date.fromisoformat(published)
            for gap in gaps[gaps.symbol.eq(symbol)].to_dict('records'):
                if abs((published - date.fromisoformat(gap['date'])).days) > spec['window_calendar_days']: continue
                path = doc.get('source_file') or doc.get('file')
                digest = doc.get('source_sha256') or doc.get('sha256')
                present = bool(path and (ROOT / path).is_file())
                if present:
                    source_hashes.setdefault(path, sha(path))
                valid = bool(present and digest and source_hashes[path] == digest)
                leads.append(dict(gap_date=gap['date'], symbol=symbol, announcement_id=str(doc['announcement_id']),
                    published_date=published.isoformat(), title=title, metadata_file=metadata, metadata_row=index,
                    source_file=path, source_sha256=digest, local_hash_verified=valid,
                    issuer_record_date_verified=False))
    leads.sort(key=lambda r:(r['gap_date'],r['symbol'],r['announcement_id'],r['metadata_file'],r['metadata_row']))
    keys = sorted({(r['gap_date'], r['symbol']) for r in leads if r['local_hash_verified']})
    selected_keys = keys[:spec['review_gap_keys_limit']]
    selected = {}
    for lead in leads:
        if not lead['local_hash_verified'] or (lead['gap_date'],lead['symbol']) not in selected_keys: continue
        key = (lead['symbol'],lead['announcement_id'],lead['source_sha256'])
        row = selected.setdefault(key, dict(symbol=lead['symbol'],announcement_id=lead['announcement_id'],
            published_date=lead['published_date'],title=lead['title'],source_file=lead['source_file'],
            source_sha256=lead['source_sha256'],gap_dates=[],metadata_bindings=[]))
        assert row['published_date'] == lead['published_date']
        if lead['gap_date'] not in row['gap_dates']: row['gap_dates'].append(lead['gap_date'])
        row['metadata_bindings'].append(dict(file=lead['metadata_file'],row=lead['metadata_row']))
    packet = sorted(selected.values(),key=lambda r:(min(r['gap_dates']),r['symbol'],r['announcement_id']))
    for name,value in [('all_metadata_leads.json',leads),('review_documents.json',packet)]:
        with (output / name).open('x') as handle:
            json.dump(value,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    summary = dict(status='V116_METADATA_INVENTORY_ONLY_NOT_ISSUER_DATE_CERTIFICATION',
        finished_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        all_record_date_gaps=len(gaps),metadata_files=len(spec['metadata_files']),lead_rows=len(leads),
        gaps_with_hash_qualified_local_leads=len(keys),selected_gap_keys=[dict(date=d,symbol=s) for d,s in selected_keys],
        selected_source_documents=len(packet),source_pdf_hashes_verified=source_hashes,
        selection_uses_returns=False,new_http_requests=0,new_account_replays=0,new_model_fits=0,
        issuer_dates_certified=0,qualified_win_rate=None,
        output_sha256={name:sha(output / name) for name in ['all_metadata_leads.json','review_documents.json']})
    with (output / 'summary.json').open('x') as handle:
        json.dump(summary,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('source_pdf_hashes_verified','output_sha256','selected_gap_keys')},ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
