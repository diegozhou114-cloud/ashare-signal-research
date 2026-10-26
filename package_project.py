"""生成可交付项目包与文件校验清单，不包含已作废初测或大体积原始缓存。"""
from pathlib import Path
import hashlib,json,zipfile,importlib.metadata,platform
root=Path('/var/minis/shared/ashare_signal')
versions={m:importlib.metadata.version(m)for m in ['lightgbm','numpy','pandas','scipy','scikit-learn','requests','joblib']}
(root/'environment.json').write_text(json.dumps({'python':platform.python_version(),'platform':platform.platform(),'packages':versions,'lightgbm_build':'Alpine aarch64 musl; CPU; USE_OPENMP=OFF; -O0; n_jobs=1','system_packages':'py3-numpy py3-pandas py3-scipy py3-scikit-learn py3-joblib py3-requests','warning':'LightGBM必须适配平台；禁止直接加载不可信joblib'},ensure_ascii=False,indent=2))
keep=[]
for p in root.rglob('*'):
    if not p.is_file():continue
    rel=p.relative_to(root)
    if any(x in rel.parts for x in ['archive_invalid_qfq','__pycache__','bars','bars_hfq','raw']):continue
    if rel.suffix in ['.zip','.log']or rel.name=='manifest.json':continue
    if rel.parts and rel.parts[0] in ('data_v3','models_v3'):continue
    keep.append(p)
manifest={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()for p in keep}
(root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
keep.append(root/'manifest.json')
with zipfile.ZipFile(root/'ashare_research_v2.zip','w',zipfile.ZIP_DEFLATED)as z:
    for p in keep:z.write(p,str(Path('ashare_signal')/p.relative_to(root)))
print('delivery_files',len(keep),'zip_bytes',(root/'ashare_research_v2.zip').stat().st_size,'versions',versions)
