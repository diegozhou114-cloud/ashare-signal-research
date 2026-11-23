"""Exercise the dated observation collector without a cache for two live symbols."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_quote_observation_v164 import collect_originals
from asr_forward_akshare_v80 import checked, committed, sha, write_json
from asr_forward_v53 import current_session


def run(protocol):
    committed(ROOT/protocol)
    spec=json.loads((ROOT/protocol).read_bytes())
    for name,digest in spec['frozen_sha256'].items():
        checked(name,digest)
    current_session(spec['day'],datetime.now(timezone.utc))
    directory=ROOT/spec['data_directory']
    output=ROOT/spec['report_directory']
    if directory.exists() or output.exists():
        raise FileExistsError('Do not overwrite live observation evidence')
    directory.mkdir(parents=True)
    output.mkdir(parents=True)
    rows,count=collect_originals(spec['symbols'],{},directory,spec['day'],spec['budget'])
    routes=[json.loads(p.read_bytes()) for p in sorted((directory/'live/vendor').glob('*/route.json'))]
    result=dict(protocol_sha256=sha(ROOT/protocol),symbols=spec['symbols'],complete=sum(r['ok'] for r in rows),actual_http_requests=count,
        used_cache=False,rows=rows,routes=routes,rankings_generated=False,qualified_win_rate=None,
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()})
    write_json(output/'summary.json',result)
    print('Valid live stock rows',result['complete'],'requests',count)


if __name__=='__main__':
    run(sys.argv[1])
