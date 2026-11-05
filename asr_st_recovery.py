"""One bounded serial recovery pass; immutable attempt paths preserve failures."""
import json
from pathlib import Path
import subprocess
import sys
import time

from asr_reference_ingest import ROOT, dump, sha


def recover_one(symbol, out, spec, worker_path):
    attempts=[]
    for attempt in range(1,spec['attempts']+1):
        target=out/(symbol+f'__attempt{attempt}.json')
        log=target.with_suffix('.log')
        error=None
        try:
            response=subprocess.run([sys.executable,str(worker_path),'--worker','st',
                '--symbol',symbol,'--output',str(target),'--start','2013-01-01','--end','2026-10-23'],
                capture_output=True,text=True,timeout=spec['timeout_seconds_per_attempt'])
            log.write_text(response.stdout+'\n'+response.stderr)
            if response.returncode:raise ValueError(response.stderr[-600:])
            receipt=json.loads(target.read_text())
            if receipt.get('error_code')!='0' or not receipt.get('rows'):
                raise ValueError('Provider error/empty response is not coverage')
        except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
            error=type(exc).__name__+': '+str(exc)[:700]
            if not log.exists():log.write_text(error)
        item=dict(attempt=attempt,ok=error is None,error=error,log_sha256=sha(log))
        if target.exists():item.update(file=target.name,sha256=sha(target))
        attempts.append(item)
        if error is None:
            return dict(symbol=symbol,source='st',ok=True,file=target.name,
                        sha256=sha(target),rows=len(receipt['rows']),attempts=attempts)
        if attempt<spec['attempts']:time.sleep(spec['pause_seconds_between_attempts_and_symbols'])
    return dict(symbol=symbol,source='st',ok=False,rows=0,attempts=attempts)


def run():
    data=ROOT/'data_research/asr_v6'
    checkpoint=json.loads((data/'collection_all.json').read_text())
    st=[r for r in checkpoint['results'] if r['source']=='st']
    if len(st)!=len(checkpoint['requested_symbols']):raise ValueError('Initial ST phase still active')
    initial=ROOT/'asr_reference_ingest.py'
    if sha(initial)!=checkpoint['source_sha256']:raise ValueError('Initial collector changed during collection')
    spec_path=ROOT/'research/asr_v6_recovery.json'
    spec=json.loads(spec_path.read_text())
    directory=data/'st_recovery';directory.mkdir(exist_ok=False)
    worker_path=directory/'collector_initial.py';worker_path.write_bytes(initial.read_bytes())
    dump(directory/'initial_st_phase.json',st)
    failed=[r['symbol'] for r in st if not r['ok']]
    manifest=dict(spec_sha256=sha(spec_path),initial_source_sha256=sha(worker_path),
                  recovery_source_sha256=sha(Path(__file__)),initial_st_phase_sha256=sha(directory/'initial_st_phase.json'),
                  requested_symbols=failed,complete=False,results=[])
    dump(directory/'manifest.json',manifest)
    for symbol in failed:
        result=recover_one(symbol,directory,spec,worker_path)
        manifest['results'].append(result)
        dump(directory/'manifest.json',manifest)
        print('ASR serial recovery',symbol,result['ok'],flush=True)
        time.sleep(spec['pause_seconds_between_attempts_and_symbols'])
    manifest['complete']=True;dump(directory/'manifest.json',manifest)
    print('RECOVERY COMPLETE',len(failed),'success',sum(r['ok'] for r in manifest['results']),flush=True)


if __name__=='__main__':run()
