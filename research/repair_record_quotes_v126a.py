"""Extend four truncated date-table quotes; retain all previously reviewed facts."""
from copy import deepcopy
from datetime import datetime, timezone
import json

from verify_record_dates_v126 import ROOT, read, sha

OLD = 'reports_v3/asr_v126/primary_record_dates_20261119/source_facts.json'
OUTPUT = 'reports_v3/asr_v126a/primary_record_dates_20261119'


def write(name, value):
    with (ROOT / OUTPUT / name).open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def run():
    old = read(OLD)
    assert sha(OLD) == '122e339b8381e77c1237a8c619cf97be76ba04220dca7f5790c574c92ccafd33'
    revised = deepcopy(old)
    document = next(d for d in revised['documents'] if d['announcement_id'] == '1203546059')
    changes = []
    for field in ('record_date', 'ex_date'):
        for proof in document['contextual_date_quotes'][field]:
            assert len(proof['fragments']) == 1
            quote = proof['fragments'][0]
            text = (ROOT / f'data_research/asr_v126/record_date_pages_20261119/1203546059_{quote["page"]}.txt').read_text()
            assert text[quote['start']:quote['end']] == quote['quote']
            assert quote['quote'].endswith('2017/6/1 2')
            assert text[quote['end'] - 1:quote['end'] + 8] == '2017/5/31'
            before = deepcopy(quote)
            quote['end'] += 8
            quote['quote'] = text[quote['start']:quote['end']]
            changes.append(dict(announcement_id='1203546059', field=field, before=before, after=deepcopy(quote)))
    assert len(changes) == 4 and old['events'] == revised['events']
    (ROOT / OUTPUT).mkdir(parents=True, exist_ok=False)
    write('source_facts.json', revised)
    write('quote_repair_receipt.json', dict(repaired_at=datetime.now(timezone.utc).isoformat(),
        parent_source_facts=OLD, parent_source_facts_sha256=sha(OLD), changes=changes,
        all_other_fields_unchanged=True, new_visual_review=False, new_http_requests=0,
        new_account_replays=0, new_model_fits=0, qualified_win_rate=None))
    print(dict(extended_quotes=len(changes), changed_dates=0, changed_other_facts=0))


if __name__ == '__main__':
    run()
