"""Publish daily-entry engineering evidence, retaining all historical performance claims."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v56'
REPORT='docs/asr-v56-daily-source-and-comparison-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def save(name,value,exclusive=True):
    with (ROOT/name).open('x' if exclusive else 'w') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    old=load('reports_v3/asr_v55/summary.json');verified=load('reports_v3/asr_v56/entry_verification.json')
    evaluation=next((ROOT/'reports_v3/asr_comparison_v56/evaluations').glob('*/evaluation.json'))
    summary=dict(name='asr',phase='v56-reusable-date-bound-source-and-comparison-entry',
        generated_at=datetime.now(timezone.utc).isoformat(),status='PAPER_ONLY_BLOCKED',capital_cny=200000,short_term_cap_fraction=1,
        last_verified_replay=old['last_verified_replay'],last_verified_accounts=18,
        last_verified_groups=old['last_verified_groups'],last_verified_account_progress=old['last_verified_account_progress'],
        implementation_registration_commit='6cebd4b',observation_commit='ef86290',
        daily_source_implementation='asr_daily_source_v56.py',comparison_implementation='asr_comparison_v56.py',
        source_profile='research/asr_v56_daily_profile.json',comparison_spec='research/asr_v56_comparison.json',
        requested_fixed_cohort=3052,universe_asof='2026-11-13',full_current_exchange_universe=False,
        same_date_source_runs=2,same_date_attempts_remaining=0,new_source_calls=0,new_source_runs=0,
        new_signal_days=0,legacy_signal_days=1,legacy_candidates_retained=1252,legacy_targets_unchanged=True,
        primary_captured_days=0,future_sessions_observed=0,quoted_targets_ready=0,
        evaluation_file=str(evaluation.relative_to(ROOT)),new_rankings_generated=False,
        full_pool_capture_complete=False,real_complete_capture_branch_verified=False,
        synthetic_complete_capture_and_real_frozen_models_verified=True,shared_source_budget_verified=True,
        contract_commit_and_date_guards_verified=True,duplicate_evaluation_denied=True,
        tests=236,new_synthetic_tests=26,old_rules_compatibility_tests=14,preserved_file_count=verified['preserved_files'],
        future_returns_observed=False,new_market_replay=False,model_retrained=False,parameter_search=False,
        strict_pit_qualified=False,actual_broker_reconciled=False,old_outputs_modified=False,
        all_six_conditional_alternatives_preserved=True,model_promotion_allowed=False,
        qualified_win_rate=None,whole_history_net_metrics=None,probabilities=None,weighted_result=None,global_return_bounds=None)
    files=['research/asr_v56_daily_profile.json','research/asr_v56_comparison.json',
        'reports_v3/asr_v56/entry_verification.json','reports_v3/asr_v56/preservation_verification.json',
        'reports_v3/asr_v56/preregister_tests.json','reports_v3/asr_v56/shared_budget_status.json',str(evaluation.relative_to(ROOT))]
    summary['input_sha256']={name:sha(ROOT/name) for name in files}
    save('reports_v3/asr_v56/summary.json',summary)
    protocol=dict(phase='v57-registered-only-source-readiness-and-pre-outcome-comparison-methods',
        registered_at=datetime.now(timezone.utc).isoformat(),registered_only=True,
        prior_summary_sha256=sha(PUB/'summary.json'),status='PAPER_ONLY_BLOCKED',
        capital_cny=200000,short_term_cap_fraction=1,november13_source_attempts_remaining=0,
        priorities=[
            'On the next actual Shanghai trading date after15:10, run the v56 read-only status, prepare and commit a date-bound contract, then use the single serialized capture; never backfill or reset shared date budgets.',
            'If current benchmark and all4 fixed paired pilots are ready, follow the same live capture process until terminal. Complete the exact3052 fixed-cohort source collection or retain explicit failures/unattempted symbols; do not relabel it refreshed current all-market coverage.',
            'Commit complete-source captures and original asr/Ridge rankings before same-date registration. Then commit the signal seal and market bundle before evaluation, continuing the pinned v55 diagnostic without counting it as another signal.',
            'Before future target inspection, implement and preregister a paired nonoverlapping-cohort summary with explicit missingness and dependence limits; no automatic winner/promotion or probability from source availability.',
            'Any refreshed exchange universe or candidate factor/model change needs its own frozen data rules, chronological train/validation limits, untouched later evidence and comparison with original asr/Ridge. Quote diagnostics remain distinct from executable net profit.'
        ],new_source_collected=False,new_market_replay=False,qualified_win_rate=None,whole_history_net_metrics=None)
    save('research/asr_v57_next_step_protocol.json',protocol)
    block=('新增按真实当日准备并提交协议的采集入口，跨v54／v56共享每日2次预算，加入进程锁和串行查询间隔；'
        '同日基准及4样本就绪后才全量。新比较入口校验来源／观察时钟／文件指纹，并只读继承v55封存信号。'
        '固定3052只名单不冒充更新后的全A股池。\n\n'
        '236项测试通过，含26项新合成测试和14项兼容测试；实际复核旧1252条目标逐字一致，'
        '1382文件保全通过。新行情请求、新采集、新信号日和未来收益均为0，今日额度仍为0。'
        '完整池真实采集尚未跑通，没有模型胜率提高证据；合格胜率及全历史净指标null，保持`PAPER_ONLY_BLOCKED`。')
    for name in ['README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        path=ROOT/name;before=path.read_text();prefix='../' if name.startswith('reports_v3/') else ''
        title='## 最新进展：asr v56接通日常采集与前向比较' if name=='README.md' else '## 2026-11-13：asr v56接通日常采集与前向比较'
        tail=before[before.index('## 历史v10'):] if name=='README.md' else before.split('\n\n',1)[1]
        links=f'[本轮报告]({prefix}{REPORT}) · [摘要]({"asr_v56/summary.json" if prefix else "reports_v3/asr_v56/summary.json"}) · [下一轮协议]({prefix}research/asr_v57_next_step_protocol.json)。'
        path.write_text(before.split('\n\n',1)[0]+'\n\n'+title+'\n\n'+block+'\n\n'+links+'\n\n'+tail)
    validation=load('reports_v3/validation.json')
    validation['prior_latest_research_before_v56']=validation['latest_research']
    validation['latest_research']='asr_v56_daily_source_and_comparison'
    validation[validation['latest_research']]=summary
    save('reports_v3/validation.json',validation,exclusive=False)
    print('Published daily-entry evidence;no new model-performance claim')


if __name__=='__main__':run()
