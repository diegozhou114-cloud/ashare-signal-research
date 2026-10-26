import json
from data_sources import collect,ROOT
if __name__=='__main__':
    cfg=json.loads((ROOT/'config.json').read_text())
    u,b,m=collect(cfg)
    print(json.dumps({'selected':len(u),'good':len(b),'benchmark_last':str(b['sh000300'].date.max()) if 'sh000300' in b else None,'errors':len(m['errors'])},ensure_ascii=False),flush=True)
