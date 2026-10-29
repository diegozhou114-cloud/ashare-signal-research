"""受控模型迭代控制器：只评估候选/生成优化建议，不替换生产模型。"""
import json,hashlib
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
ROOT=Path('/var/minis/shared/ashare_signal');OUT=ROOT/'reports_v3';CN=ZoneInfo('Asia/Shanghai')
def run():
 now=datetime.now(CN);v=json.loads((OUT/'validation.json').read_text());status=json.loads((OUT/'daily_status.json').read_text())if(OUT/'daily_status.json').exists()else{};intraday=json.loads((OUT/'intraday_latest.json').read_text())if(OUT/'intraday_latest.json').exists()else{};verify=json.loads((OUT/'open5_verification_status.json').read_text())if(OUT/'open5_verification_status.json').exists()else{}
 blockers=[];actions=[]
 if not v.get('data_status',{}).get('history_gate',False):blockers.append('历史数据覆盖门槛未通过')
 if v.get('gate',{}).get('statistical_gate_passed') is not True:blockers.append('当前生产模型统计门槛未通过')
 if v.get('gate',{}).get('live_trading_approved') is not True:blockers.append('正式交易未批准')
 if status.get('status') not in ('OK_PAPER_ONLY','OK'):blockers.append('最近日常更新状态不是OK')
 if intraday.get('interpretation',{}).get('potential_signal'):actions.append('候选研究：加入开盘缺口/盘中强弱/市场广度/波动率状态特征，固定样本外重测')
 actions.append('继续积累开盘五分钟原始计划及5交易日结果；不得回写原计划')
 actions.append('保持LightGBM与Ridge、同成本等权基准并行比较')
 obj={'generated_at':now.isoformat(),'status':'CANDIDATE_ONLY_BLOCKED','production_model_change_allowed':False,'live_trading_allowed':False,'blockers':blockers,'candidate_actions':actions,'current_model':{'version':'v3.0.0','lgb_cum':v.get('metrics',{}).get('lightgbm',{}).get('cumulative_return'),'ridge_cum':v.get('metrics',{}).get('linear',{}).get('cumulative_return'),'benchmark_cum':v.get('metrics',{}).get('lightgbm',{}).get('benchmark_same_cost',{}).get('cumulative_return'),'forward_verified':verify.get('total_records',0)},'promotion_rule':'候选不得覆盖models_v3；必须通过固定滚动样本外、基线、数据门槛和至少60个交易日纸面验证后人工批准'}
 (OUT/'iteration_status.json').write_text(json.dumps(obj,ensure_ascii=False,indent=2));print(json.dumps(obj,ensure_ascii=False));return obj
if __name__=='__main__':run()
