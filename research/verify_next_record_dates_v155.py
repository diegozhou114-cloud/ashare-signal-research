"""Verify exact record-close identity from two original implementation announcements."""
from datetime import datetime, timezone
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    spec = read(protocol)
    for path,digest in spec['frozen_sha256'].items():
        assert sha(path)==digest,path
    events = []
    for target in spec['targets']:
        packet = read(target['collection'])
        if target.get('collection_protocol'):
            assert packet['protocol_sha256'] == sha(target['collection_protocol'])
            original, = [r for r in packet['results'] if r['announcement_id']==target['announcement_id']]
            assert original['ok'] and original['response']['sha256']==sha(target['file'])
            assert original['response']['file']==target['file'] and original['url']==target['url']
        else:
            original, = [r for r in packet if r['announcement_id']==target['announcement_id']]
            assert original['download_ok'] and original['symbol']==target['symbol']
            assert original['file']==target['file'] and original['sha256']==sha(target['file'])
            assert original['url']==target['url'] and original['published_date']==target['publication_date']
        catalogue = read(target['catalogue'])
        assert catalogue['directory_complete'] and catalogue['symbol']==target['symbol']
        catalogue_row, = [r for r in catalogue['rows'] if r['announcement_id']==target['announcement_id']]
        assert catalogue_row['url']==target['url'] and catalogue_row['published_date']==target['publication_date']
        assert not any(r['published_date'] >= target['publication_date'] and (
            ('更正' in r['title'] or '补充' in r['title']) or
            ('实施公告' in r['title'] and r['announcement_id']!=target['announcement_id']))
            for r in catalogue['rows'])
        assert catalogue_row['published_date'] <= target['record_date'] < target['ex_date']
        pdf = PdfReader(ROOT/target['file'])
        checks = []
        for ref in target['checks']:
            page=ref['page']
            span,_=match(pdf.pages[page-1].extract_text() or '',ref['expression'])
            checks.append(dict(page=page,**span))
        events.append(dict(symbol=target['symbol'],record_date=target['record_date'],ex_date=target['ex_date'],
            event_key=target['symbol']+':'+target['ex_date'],primary_announcement_id=target['announcement_id'],
            primary_announcement_date=target['publication_date'],primary_source_file=target['file'],
            primary_source_sha256=sha(target['file']),source_bindings=checks,terms_complete=False,
            shares_credit_proven=False,historical_pit_certified=False))
    out=ROOT/spec['output']
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as stream:
        json.dump(dict(status='PASS_V155_TWO_EXACT_PRIMARY_RECORD_DATES',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),verified_date_events=events,qualified_win_rate=None),stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    print('Verified',[(e['symbol'],e['record_date'],e['ex_date']) for e in events])


if __name__=='__main__':
    run(sys.argv[1])
