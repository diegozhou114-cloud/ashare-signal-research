"""Publish the sealed forward-comparison state without rewriting prior evidence."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v55'
REPORT='docs/asr-v55-sealed-forward-comparison-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def write(name,value,exclusive=True):
    with (ROOT/name).open('x' if exclusive else 'w') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    old=load('reports_v3/asr_v54/summary.json')
    verified=load('reports_v3/asr_v55/comparison_verification.json')
    preserved=load('reports_v3/asr_v55/preservation_verification.json')
    evaluation=next((PUB/'evaluations').glob('*/evaluation.json'))
    second='reports_v3/asr_v54/2026-11-13/20261113T083806098534Z/capture.json'
    summary=dict(name='asr',phase='v55-sealed-forward-comparison-and-final-daily-source-check',
        generated_at=datetime.now(timezone.utc).isoformat(),status='PAPER_ONLY_BLOCKED',capital_cny=200000,short_term_cap_fraction=1,
        last_verified_replay=old['last_verified_replay'],last_verified_accounts=18,
        last_verified_groups=old['last_verified_groups'],last_verified_account_progress=old['last_verified_account_progress'],
        comparison_registration_commit='cb0f405',signal_seal_commit='6b3c708',
        signal_date='2026-11-13',signal_generated_at=verified['signal_generation_time'],
        signal_registered_at=verified['signal_registration_time'],signal_scope='diagnostic_subset',
        sealed_signal_days=1,sealed_candidates=1252,signal_exchange='sh_only',shared_features=66,
        models_recomputed=['asr','ridge'],observation_source_symbols=1339,primary_captured_days=0,
        future_sessions_observed=0,quoted_targets_ready=0,evaluation_file=str(evaluation.relative_to(ROOT)),
        same_date_source_runs=2,same_date_attempts_remaining=0,second_source_capture=second,
        second_check_login_code='10002007',second_check_failure='网络接收错误。',
        second_check_http_clock_requests=1,second_check_history_queries=0,blocked_host_new_requests=0,
        requested_candidates=3052,second_check_attempted_stock_symbols=0,second_check_unattempted_stock_symbols=3052,
        second_check_stock_source_failures=0,full_pool_capture_complete=False,new_rankings_generated=False,
        duplicate_evaluation_blocked=True,source_budget_guard_verified=True,
        tests=196,new_synthetic_tests=14,preserved_file_count=preserved['checked_files'],
        future_returns_observed=False,new_market_replay=False,model_retrained=False,parameter_search=False,
        strict_pit_qualified=False,actual_broker_reconciled=False,old_outputs_modified=False,
        all_six_conditional_alternatives_preserved=True,model_promotion_allowed=False,
        qualified_win_rate=None,whole_history_net_metrics=None,probabilities=None,weighted_result=None,global_return_bounds=None)
    inputs=['research/asr_v55_comparison.json','asr_comparison_v55.py','test_comparison_v55.py',
        'reports_v3/asr_v55/comparison_verification.json','reports_v3/asr_v55/preservation_verification.json',
        'reports_v3/asr_v55/preregister_tests.json',second,str(evaluation.relative_to(ROOT))]
    summary['input_sha256']={name:sha(ROOT/name) for name in inputs}
    write('reports_v3/asr_v55/summary.json',summary)
    next_step=dict(phase='v56-registered-only-daily-source-readiness-and-continuing-forward-evidence',
        registered_at=datetime.now(timezone.utc).isoformat(),registered_only=True,
        prior_summary_sha256=sha(PUB/'summary.json'),status='PAPER_ONLY_BLOCKED',
        capital_cny=200000,short_term_cap_fraction=1,same_date_attempts_remaining=0,
        priorities=[
            'No more November13 source calls or budget reset. A later actual trading date needs a separately committed date-bound source contract before collection; never run the old date contract to backfill a signal.',
            'Generalize the existing frozen-date capture entry only as necessary for future daily use, with exclusive date directories, current provider/benchmark/pilot clocks and source circuit guards. Freeze code, tests and contract before any new rankings or outcomes.',
            'When a source is current, finish all3052 originally requested candidates under the frozen definition, or refresh the exchange-list universe under a separately frozen protocol. Preserve missing and unattempted identities; no source-available subset as primary.',
            'Commit a successful capture and both fixed-model rankings, then register on the same date after15:10 and before the next entry open. Retain all daily signals; primary five-session schedule anchors only on a complete source capture.',
            'Archive later raw/hfq observations without rewriting earlier vintages. Extend the observed benchmark calendar and evaluate old seals only at exact first/sixth following-session opens; report missing/eligibility/execution uncertainty.',
            'Before any pooled comparison or candidate factor/algorithm upgrade, separately preregister the selector, dependence-aware analysis and untouched later evidence. Do not tune from known prospective PnL or claim120 sessions automatically establishes superiority.'
        ],new_source_collected=False,new_market_replay=False,qualified_win_rate=None,whole_history_net_metrics=None)
    write('research/asr_v56_next_step_protocol.json',next_step)
    block=('`cb0f405`先冻结比较实现，`6b3c708`封存11月13日asr／Ridge同输入排名。'
        '1,252只沪市子样本全部保留，首次评估为等待后续交易日，未来目标0条、完整主验证日0天；'
        '报价诊断、合格胜率和全历史净指标均未产生。\n\n'
        '16:38执行当日最后一次Baostock检查，登录返回网络接收错误；历史查询0次、个股尝试0只、'
        '3,052只均为未尝试，当日额度已用完。196项测试及独立排名／行情指纹／空目标核验通过，'
        '1,344历史文件保全通过；重复评估与超预算调用均被拒绝。状态仍为`PAPER_ONLY_BLOCKED`，'
        '没有胜率提高或asr优于Ridge的新证据。')
    for name in ['README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        path=ROOT/name;before=path.read_text()
        prefix='../' if name.startswith('reports_v3/') else ''
        links=f'[本轮报告]({prefix}{REPORT}) · [摘要]({"asr_v55/summary.json" if prefix else "reports_v3/asr_v55/summary.json"}) · [下一轮协议]({prefix}research/asr_v56_next_step_protocol.json)。'
        title='## 最新进展：asr v55封存前向比较，等待真实未来结果' if name=='README.md' else '## 2026-11-13：asr v55封存前向比较，等待真实未来结果'
        if name=='README.md':tail=before[before.index('## 历史v10'):]
        else:tail=before.split('\n\n',1)[1]
        path.write_text(before.split('\n\n',1)[0]+'\n\n'+title+'\n\n'+block+'\n\n'+links+'\n\n'+tail)
    validation=load('reports_v3/validation.json')
    validation['prior_latest_research_before_v55']=validation['latest_research']
    validation['latest_research']='asr_v55_sealed_forward_comparison'
    validation[validation['latest_research']]=summary
    write('reports_v3/validation.json',validation,exclusive=False)
    print('Published v55 summary and current status; prior evidence retained')


if __name__=='__main__':run()
