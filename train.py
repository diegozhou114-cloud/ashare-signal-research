import os
for k in ['OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS']:os.environ[k]='1'
import argparse,json
from data_sources import ROOT,collect
from model_pipeline import train_all
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--refresh',action='store_true');a=p.parse_args()
    cfg=json.loads((ROOT/'config.json').read_text());u,b,meta=collect(cfg,a.refresh)
    if 'sh000300' not in b:raise RuntimeError('缺少基准行情，停止建模')
    if len(b)<cfg['max_symbols']*.85:raise RuntimeError('历史覆盖低于85%，停止建模')
    train_all(u,b,cfg)
