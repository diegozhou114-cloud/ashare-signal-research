"""Source boundary for an affirmative full-day pause; no new execution."""
from datetime import datetime, timezone
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd
import pymupdf

from asr_inherited_pauses_v96 import classify
from asr_net_cohorts_v94 import common_comparisons

ROOT=Path(__file__).resolve().parent


def read(path):return json.loads(path.read_text())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def compact(text):return ''.join(text.split())


def write(path,value):
    with path.open('x') as out:json.dump(value,out,ensure_ascii=False,indent=2,allow_nan=False);out.write('\n')


def validate_binding(binding):
    assert binding['symbol']=='sh600707'
    catalog=read(ROOT/binding['catalog_file']);assert sha(ROOT/binding['catalog_file'])==binding['catalog_sha256']
    texts={}
    locations={'ONE_FULL_DAY':('62295923',2),'ST_START':('62295923',1),'ST_LIMIT':('62295923',2),'PRIOR_WARNING':('62190410',1)}
    for p in binding['proofs']:
        assert locations[p['role']]==(p['announcement_id'],p['page'])
        assert sha(ROOT/p['source_file'])==p['source_sha256'] and sha(ROOT/p['visual_file'])==p['visual_sha256']
        with pymupdf.open(ROOT/p['source_file']) as doc:
            text=compact(doc[p['page']-1].get_text());header=compact(doc[0].get_text())[:200]
        assert re.search(r'证券代码[：:]*600707',header)
        assert hashlib.sha256(text.encode()).hexdigest()==p['compact_page_sha256']
        assert text[p['start']:p['end']]==p['quote']
        rows=[r for r in catalog['rows'] if r['announcement_id']==p['announcement_id']]
        assert len(rows)==1 and rows[0]['symbol']=='sh600707'
        assert rows[0]['published_date']==p['published_date'] and rows[0]['url']==p['url']
        texts[p['role']]=p['quote']
    assert texts=={
        'ONE_FULL_DAY':'公司股票将于2013年3月29日停牌一天',
        'ST_START':'实行退市风险警示的起始日：2013年4月1日。',
        'ST_LIMIT':'股票报价的日涨跌幅限制为5％。',
        'PRIOR_WARNING':'本公司股票在2012年度报告披露后将被实施“退市风险警示”的特别处理。'}
    assert len(binding['proofs'])==4
    assert binding['full_session_date']=='2013-03-29' and binding['st_effective_date']=='2013-04-01'
    assert binding['st_limit_fraction']==0.05 and binding['prior_warning_published_date']=='2013-03-07'
    assert binding['actual_broker_or_full_PIT_certified'] is False
    assert binding['risk_warning_removed'] is False
    return dict(fact_id='v99_sh600707_one_full_day',symbol='sh600707',start_date='2013-03-29',
        start_precision='OPEN',end_date='2013-03-29',end_kind='CONFIRMED_THROUGH_INCLUSIVE',
        opening_bound_basis='AFFIRMATIVE_ONE_FULL_TRADING_DAY',original_binding=binding)


def run(protocol):
    spec=read(ROOT/protocol)
    for p,h in spec['frozen_sha256'].items():assert sha(ROOT/p)==h,p
    assert {n:version(n) for n in spec['versions']}==spec['versions']
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    output=ROOT/spec['data_directory'];public=ROOT/spec['report_directory']
    if output.exists() or public.exists():raise FileExistsError('No overwrite')
    fact=validate_binding(read(ROOT/spec['binding']));facts=[fact]
    output.mkdir(parents=True);public.mkdir(parents=True);write(output/'validated_facts.json',facts)
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    results=[];reclassified=0;newly=0
    with (gzip.open(ROOT/spec['v95a_cases'],'rt') as original,gzip.open(ROOT/spec['parent_classifications'],'rt') as parent,
          (output/'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream):
        for line in original:
            detail=json.loads(line);parent_line=next(parent);prior=json.loads(parent_line)
            digest=hashlib.sha256(line.encode()).hexdigest();assert prior['source_case_line_sha256']==digest
            detail['result']=prior['result'];result,proofs=classify(detail,facts,calendar)
            reclassified+=len(proofs);newly+=prior['result']['net_return'] is None and result['net_return'] is not None
            results.append(result)
            record=dict(result=result,new_no_sale_explanations=proofs,source_case_line_sha256=digest,
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),
                execution_replayed=False,original_economic_trace_unchanged=True)
            stream.write((json.dumps(record,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
        assert next(parent,None) is None
    assert len(results)==6030
    write(public/'case_results.json',results)
    write(public/'summary.json',dict(phase='v99-full-day-issuer-pause-no-sale-classification',finished_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),protocol_sha256=sha(ROOT/protocol),
        case_records=len(results),reclassified_unknown_inputs=reclassified,newly_resolved_cases=newly,comparisons=common_comparisons(results),
        new_http_requests=0,account_replays=0,new_fills=0,new_model_fits=0,unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for base in [output,public] for p in base.rglob('*') if p.is_file()}))


if __name__=='__main__':
    def offline(*args,**kwargs):raise AssertionError('Classification is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):run(sys.argv[1])
