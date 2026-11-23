"""Bounded public HTTP: retain the response, then stop a blocked host for this run."""
from datetime import datetime, timezone
from pathlib import Path
import time
from urllib.parse import urlsplit

import requests

from asr_forward_v53 import ROOT,sha,write_json


class SourceBlocked(RuntimeError):
    pass


def response_block_reason(status, body):
    if b'waf.tencent.com/501page.html' in body:
        return 'TENCENT_WAF_VALIDATION'
    if status in {401,403,429}:
        return 'HTTP_ACCESS_OR_RATE_RESTRICTION_'+str(status)
    return None


class GuardedHTTP:
    def __init__(self, directory, blocked_hosts=(), minimum_interval=1.):
        self.directory=Path(directory)
        self.blocked={host:'PRESERVED_PRIOR_BLOCK' for host in blocked_hosts}
        self.minimum_interval=minimum_interval
        self.last_started=None
        self.calls=0

    def get(self,url,params=None):
        host=urlsplit(url).hostname
        if host in self.blocked:
            raise SourceBlocked(host+': '+self.blocked[host])
        if self.last_started is not None:
            delay=self.minimum_interval-(time.monotonic()-self.last_started)
            if delay>0:time.sleep(delay)
        self.last_started=time.monotonic()
        self.directory.mkdir(parents=True,exist_ok=True)
        index=self.calls;self.calls+=1
        row=dict(url=url,params=params,host=host,started_at=datetime.now(timezone.utc).isoformat())
        try:
            response=requests.get(url,params=params,timeout=(5,15),allow_redirects=False)
            path=self.directory/f'http{index}.bin'
            with path.open('xb') as f:f.write(response.content)
            row.update(file=str(path.relative_to(ROOT)),sha256=sha(path),status=response.status_code,
                       final_url=response.url,http_date=response.headers.get('Date'))
            reason=response_block_reason(response.status_code,response.content)
            if reason:
                self.blocked[host]=reason
                row['block_reason']=reason
                raise SourceBlocked(host+': '+reason)
            response.raise_for_status()
            if 300<=response.status_code<400:raise ValueError('Redirect not followed; source needs review')
            return response
        except Exception as exc:
            row['error']=type(exc).__name__+': '+str(exc)[:500]
            raise
        finally:
            row['finished_at']=datetime.now(timezone.utc).isoformat()
            write_json(self.directory/f'http{index}.json',row)


def balanced_symbols(rows):
    """Deterministic SH/SZ interleaving; no scores or returns enter request order."""
    groups={market:sorted(r['symbol'] for r in rows if r['symbol'].startswith(market)) for market in ['sh','sz']}
    result=[]
    for i in range(max(map(len,groups.values()),default=0)):
        for market in ['sh','sz']:
            if i<len(groups[market]):result.append(groups[market][i])
    if len(result)!=len(rows) or len(set(result))!=len(rows):raise ValueError('Unknown or duplicate identity')
    return result
