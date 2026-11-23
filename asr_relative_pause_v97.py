"""Conservative source boundary for an issuer's relative 'effective today' notice."""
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
    proofs=binding['proofs'];texts={}
    for proof in proofs:
        path=ROOT/proof['source_file'];image=ROOT/proof['visual_file']
        assert sha(path)==proof['source_sha256'] and sha(image)==proof['visual_sha256']
        with pymupdf.open(path) as doc:
            text=compact(doc[proof['page']-1].get_text())
            assert re.search(r'证券代码[：:]*600803',compact(doc[0].get_text())[:200])
        assert hashlib.sha256(text.encode()).hexdigest()==proof['compact_page_sha256']
        assert text[proof['start']:proof['end']]==proof['quote']
        texts[proof['role']]=proof['quote']
    assert set(texts)=={'RELATIVE_START','SIGNATURE_DAY','RESUMPTION'}
    assert texts['RELATIVE_START']=='根据相关规定，公司股票自即日起停牌，待公司公告中国证监会上市公司并购重组审核委员会审核结果后复牌。'
    assert texts['SIGNATURE_DAY']=='2013年1月24日'
    assert texts['RESUMPTION']=='本公司股票将于2013年2月1日起复牌。'
    relative=next(p for p in proofs if p['role']=='RELATIVE_START')
    signature=next(p for p in proofs if p['role']=='SIGNATURE_DAY')
    resume=next(p for p in proofs if p['role']=='RESUMPTION')
    assert (relative['announcement_id'],signature['announcement_id'],resume['announcement_id'])==('62065715','62065715','62093202')
    assert relative['source_file']==signature['source_file']
    catalog=read(ROOT/binding['catalog_file']);assert sha(ROOT/binding['catalog_file'])==binding['catalog_sha256']
    for proof in proofs:
        matches=[r for r in catalog['rows'] if r['announcement_id']==proof['announcement_id']]
        assert len(matches)==1 and matches[0]['symbol']=='sh600803'
        assert matches[0]['published_date']==proof['published_date'] and matches[0]['url']==proof['url']
    rows=[r for r in catalog['rows'] if r['announcement_id']=='62065715']
    assert len(rows)==1 and rows[0]['symbol']=='sh600803'
    assert rows[0]['published_date']==binding['catalog_day']=='2013-01-25'
    assert rows[0]['url']==relative['url']
    assert binding['signature_day']=='2013-01-24'
    bound=max(binding['signature_day'],binding['catalog_day'])
    assert binding['strict_lower_bound_date']==bound and binding['actual_start_date_certified'] is False
    assert binding['resumption_exclusive_date']=='2013-02-01'
    # DATE_ONLY makes the frozen classifier use day > the conservative bound.
    # This is a classification bound, not a claim that the actual start was Jan25.
    return dict(fact_id='v97_sh600803_relative_start_conservative',symbol='sh600803',
        start_date=bound,start_precision='DATE_ONLY',end_date='2013-02-01',end_kind='RESUMPTION_EXCLUSIVE',
        start_date_is_classification_bound_not_actual_effective_date=True,original_binding=binding)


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
    with (gzip.open(ROOT/spec['v95a_cases'],'rt') as original,gzip.open(ROOT/spec['v96_classifications'],'rt') as parent,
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
    write(public/'summary.json',dict(phase='v97-relative-issuer-pause-no-sale-classification',finished_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),protocol_sha256=sha(ROOT/protocol),
        case_records=len(results),reclassified_unknown_inputs=reclassified,newly_resolved_cases=newly,comparisons=common_comparisons(results),
        new_http_requests=0,account_replays=0,new_fills=0,new_model_fits=0,unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for base in [output,public] for p in base.rglob('*') if p.is_file()}))


if __name__=='__main__':
    def offline(*args,**kwargs):raise AssertionError('Classification is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):run(sys.argv[1])
