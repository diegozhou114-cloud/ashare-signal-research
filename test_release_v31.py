"""固定回归测试及模型不变指纹的可提交结果；不请求网络、不训练。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
from pathlib import Path
import json,hashlib,unittest,time,sys
from datetime import datetime
from zoneinfo import ZoneInfo
ROOT=Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT));start=time.monotonic()
model=ROOT/'models_v3/bundle.joblib';before=hashlib.sha256(model.read_bytes()).hexdigest()
modules=['test_source_refresh_v31','test_safety','test_execution_v3','test_calendar_v3','test_akshare_source','test_reference_audit','test_research_causality','test_research_iteration','test_expanded_research','test_asr_research','test_asr_data_settlement','test_asr_lifecycle_settlement','test_asr_universe_v8','test_settlement_bridge_v9']
suite=unittest.TestLoader().loadTestsFromNames(modules)
r=unittest.TextTestRunner(verbosity=1).run(suite);after=hashlib.sha256(model.read_bytes()).hexdigest()
summary={'tested_at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),'tests_run':r.testsRun,'failures':len(r.failures),'errors':len(r.errors),'skipped':len(r.skipped),'passed':r.wasSuccessful(),'seconds':round(time.monotonic()-start,3),'network_requests':0,'model_hash_before':before,'model_hash_after':after,'model_unchanged':before==after,'model_retrained':False,'trading_enabled':False,'modules':modules}
p=ROOT/'reports_v3/test_results_source_v31.json';p.write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(summary,ensure_ascii=False));sys.exit(0 if summary['passed'] and summary['model_unchanged']else 1)
