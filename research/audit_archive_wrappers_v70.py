"""Classify previously unsupported wrappers without reading any monetary values."""
from collections import Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def run(protocol):
    spec = json.loads((ROOT/protocol).read_text())
    registration = subprocess.check_output(['git','log','-1','--format=%H','--',protocol],cwd=ROOT,text=True).strip()
    assert registration and subprocess.check_output(['git','show',registration+':'+protocol],cwd=ROOT) == (ROOT/protocol).read_bytes()
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    base = json.loads((ROOT/spec['base_protocol']).read_text())
    registry = {r['file']:r['sha256'] for r in base['sources']}
    with (ROOT/spec['schema_rows']).open() as handle:
        sources = [r for r in csv.DictReader(handle) if r['table_state'] == 'UNSUPPORTED_CONTAINER']
    assert len(sources) == 905
    aliases = set(sum(base['aliases'].values(),[]))
    output, pointer_states = [], Counter()
    for source in sources:
        file = source['source_file']; assert sha(file) == source['source_sha256']
        payload = json.loads((ROOT/file).read_text())
        raw = payload.get('raw'); nested_fields, references = [], []
        if isinstance(raw,list):
            assert all(isinstance(r,dict) for r in raw)
            nested_fields = sorted({field for row in raw for field in row})
            # Examine every row's keys; no date, price, volume or factor values.
            assert {'day','open','close'} <= set(nested_fields)
            category = 'NESTED_RAW_SCHEMA_NO_REFERENCE_FIELDS' if not aliases & set(nested_fields) else 'NESTED_REFERENCE_FIELDS_REQUIRE_NEW_PROBE'
        else:
            assert isinstance(payload.get('rows',0),int)
            assert not aliases & set(payload)
            assert all(key not in payload for key in ['fields','data','normalized_raw'])
            category = 'COLLECTION_METADATA_NOT_MARKET_ROW_TABLE'
        for key in ('raw','bars'):
            value = payload.get(key)
            if not isinstance(value,dict): continue
            assert set(value) == {'file','sha256'}
            raw_path = value['file']
            options = [raw_path,str(Path('data_research/asr_v8')/raw_path),str(Path(file).parent/raw_path)]
            matches = sorted({p for p in options if p in registry})
            assert len(matches) <= 1
            match = matches[0] if matches else None
            state = 'REGISTERED_SAME_FINGERPRINT' if match and registry[match] == value['sha256'] else 'REGISTERED_FINGERPRINT_CONFLICT' if match else 'UNRESOLVED_LOCAL_POINTER'
            pointer_states[state] += 1
            references.append(dict(field=key,file=raw_path,sha256=value['sha256'],registered_file=match,state=state))
        output.append(dict(source_file=file,source_sha256=source['source_sha256'],category=category,
            nested_raw_fields_json=json.dumps(nested_fields),
            nested_alias_fields_json=json.dumps(sorted(aliases & set(nested_fields))),
            metadata_pointers_json=json.dumps(references),new_reference_values_read=False))
    out = ROOT/spec['output']; out.mkdir(parents=True,exist_ok=False)
    with (out/'wrapper_schemas.csv').open('x',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(output[0]),lineterminator='\n');writer.writeheader();writer.writerows(output)
    counts = dict(Counter(r['category'] for r in output))
    check = dict(status='PASS_SCHEMA_AND_POINTER_INSPECTION_ONLY',registration_commit=registration,
        inspected_wrappers=len(output),category_counts=counts,metadata_pointer_states=dict(pointer_states),
        nested_schemas_with_registered_reference_aliases=sum(bool(json.loads(r['nested_alias_fields_json'])) for r in output),
        new_reference_values_read=0,qualified_limit_references=0,new_fills=0,new_account_replays=0,
        new_http_requests=0,new_market_requests=0,qualified_win_rate=None,whole_history_net_metrics=None,
        verified_at=datetime.now(timezone.utc).isoformat(),source_files_checked=len(sources),
        all_source_fingerprints_match=True,output_sha256={'wrapper_schemas.csv':sha(out/'wrapper_schemas.csv')})
    with (out/'verification.json').open('x') as handle:
        json.dump(check,handle,indent=2);handle.write('\n')
    print(json.dumps(check,indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
