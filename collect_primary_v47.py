"""Collect frozen v47 sources with explicit exact-response v46 cache provenance."""
import json
import subprocess

import collect_primary_v43 as batch
import collect_primary_repair_v34 as transport

ROOT=batch.ROOT
PUB=ROOT/'reports_v3/asr_v47'
DATA=ROOT/'data_research/asr_v47'
BaseCollector=transport.Collector


class ReusingCollector(BaseCollector):
    def __init__(self,spec):
        super().__init__(spec)
        protocol=json.loads((ROOT/'research/asr_v47_collection_protocol.json').read_text())
        for p,h in protocol['input_sha256'].items():assert transport.sha(ROOT/p)==h,p
        self.manifest=protocol['primary_reuse']['request_manifest']
        self.old=json.loads((ROOT/self.manifest).read_text())
        self.reuse_path=PUB/'cache_reuse.json'
        self.reused=json.loads(self.reuse_path.read_text()) if self.reuse_path.exists() else []
        if not self.path.exists():transport.save(self.path,[])

    def request(self,name,method,url,data=None):
        key=[method,url,data]
        old=next((r for r in self.old if r['key']==key and r['state']=='RESPONSE' and r['status_code']==200),None)
        if old:
            path=ROOT/old['file'];assert transport.sha(path)==old['sha256']
            ref=dict(key=key,file=old['file'],sha256=old['sha256'],prior_manifest=self.manifest,
                new_http_request=False,source_reviewed=False)
            if ref not in self.reused:
                self.reused.append(ref);transport.save(self.reuse_path,self.reused)
            print('REUSE',name,flush=True)
            return path
        return super().request(name,method,url,data)


if __name__=='__main__':
    protocol='research/asr_v47_collection_protocol.json'
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',protocol],cwd=ROOT,text=True).strip()
    assert (ROOT/protocol).read_bytes()==subprocess.check_output(['git','show',commit+':'+protocol],cwd=ROOT)
    batch.PUB,batch.DATA=PUB,DATA
    batch.SPEC,batch.REGISTRATION='research/asr_v47_primary_batch.json','216aac1'
    transport.Collector=ReusingCollector
    if (PUB/'collection_summary.json').exists():raise FileExistsError('Preserve completed v47 collection')
    batch.collect()
