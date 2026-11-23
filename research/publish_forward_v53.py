"""Publish reconciled source coverage and separately labelled prospective diagnostics."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v53'
DAY='2026-11-13'
REPORT='docs/asr-v53-prospective-data-capture-2026-11-13.md'


def saved(name):return json.loads((ROOT/name).read_text())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def exclusive(path,value):
    with path.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')


def run():
    first=saved(f'reports_v3/asr_v53/forward/{DAY}/capture.json')
    second=saved(f'reports_v3/asr_v53/tencent_forward/{DAY}/capture.json')
    diagnostic=saved(f'reports_v3/asr_v53/diagnostic_forward/{DAY}/capture.json')
    verified=saved('reports_v3/asr_v53/tencent_capture_verification.json')
    prior=saved('reports_v3/asr_v52/summary.json')
    assert verified['all_eligible_features_recomputed'] and verified['both_rankings_recomputed']
    assert diagnostic['scope']=='SOURCE_AVAILABLE_SUBSET_DIAGNOSTIC'
    counts={}
    rows=saved(f'reports_v3/asr_v53/tencent_forward/{DAY}/outcomes.json')
    for exchange in ['sh','sz']:
        group=[r for r in rows if r['symbol'].startswith(exchange)]
        counts[exchange]=dict(requested=len(group),source_success=sum(r['ok'] for r in group),
            source_failed=sum(not r['ok'] for r in group),feature_eligible=sum(r['eligible'] for r in group))
    inputs=['reports_v3/asr_v53/feasibility_review.json','reports_v3/asr_v53/capture_verification.json',
        'reports_v3/asr_v53/tencent_capture_verification.json','reports_v3/asr_v53/tencent_preregister_tests.json',
        'reports_v3/asr_v53/preservation_verification.json',f'reports_v3/asr_v53/diagnostic_forward/{DAY}/capture.json',
        'research/asr_v53_diagnostic_capture.json','reports_v3/asr_v52/summary.json']
    summary=dict(name='asr',phase='v53-prospective-source-available-subset-diagnostic',generated_at=datetime.now(timezone.utc).isoformat(),
        status='PAPER_ONLY_BLOCKED',capital_cny=200000,short_term_cap_fraction=1,new_market_replay=False,
        last_verified_replay='asr_v50',last_verified_accounts=18,last_verified_groups=prior['last_verified_groups'],
        last_verified_account_progress=prior['last_verified_account_progress'],source_capture_date=DAY,
        listed_rows=second['listed_rows'],main_board_rows=second['main_board_rows'],name_eligible_requested=second['name_eligible_requested'],
        eastmoney_source_success=first['source_success'],eastmoney_source_failed=first['source_failed'],
        tencent_source_success=second['source_success'],tencent_source_failed=second['source_failed'],
        common_feature_candidates=diagnostic['feature_eligible'],coverage_by_exchange=counts,
        full_pool_capture_complete=False,diagnostic_subset_published=True,counts_as_primary_complete_cohort=False,
        top20_overlap_count=diagnostic['top20_overlap_count'],future_returns_observed=False,
        model_retrained=False,parameter_search=False,strict_pit_qualified=False,actual_broker_reconciled=False,
        old_outputs_modified=False,all_six_conditional_alternatives_preserved=True,
        tests=173,preserved_file_count=verified['old_files_preserved'],qualified_win_rate=None,whole_history_net_metrics=None,
        probabilities=None,weighted_result=None,global_return_bounds=None,input_sha256={name:sha(ROOT/name) for name in inputs},
        source_limitations=['Current name filter is not full PIT/exit eligibility.','Source failures create availability bias; subset comparisons cannot stand in for the full requested universe.',
            'Tencent actual turnover amount is source-rounded; raw and hfq source timing differ.','No future labels have matured or been measured; rankings are not win probabilities.'])
    exclusive(PUB/'summary.json',summary)
    text=f'''# asr v53：免费数据批量核验与独立前向诊断

本轮完成了全量来源尝试和当日双模型诊断留证，**没有证明模型胜率提高**。20万元／100%短线情景，沪深主板、风险简称排除。原12确定性账户及6条件路径保持，历史结算缺口仍在；状态`PAPER_ONLY_BLOCKED`，合格胜率及全历史净指标仍为null。

## 已完成的实际采集

当日交易所返回{second['listed_rows']}行名单；代码过滤后主板{second['main_board_rows']}只，风险简称排除后{second['name_eligible_requested']}只全部尝试，没有市值／数量抽样上限。当前简称只是风险证据的一部分，并非完整ST／退出资格认证；沪市分页总数核对通过，深市保留全部返回XLSX，未取得独立总量认证。

| 路线 | 成功取得成对行情 | 来源失败 | 完整池排名 |
| --- | ---: | ---: | --- |
| AKShare／东方财富 | {first['source_success']} | {first['source_failed']} | 未发布 |
| 腾讯真实成交额＋及时复权 | {second['source_success']} | {second['source_failed']} | 未发布 |

东方财富先前4接口探测成功不能代表批量可靠。完整尝试持续断连；8次有限参数探测仅腾讯4项可解析，后续与原成功形状相同的4次请求仍全部断连，不能认定仅为SDK参数错误。所有错误和有响应的原始字节均留存，没有旧价填补。

Baostock两只固定样本各450行，最新仅到11月12日，含真实成交额与状态，但不冒充今日输入。腾讯普通日线没有成交额，部分第七字段为权益注记；核验脚本首次把所有行误判为固定六字段，失败日志保留，修正仅在审计器。

AKShare源码另有`newfqkline/get`扩展接口：原价已到今日且有真实成交额，复权却滞后一天。新适配器使用其原价／成交额，配合同属腾讯但及时更新的`fqkline/get`后复权；截取2025年起历史，逐股要求日期与成交量完全匹配，保留来源金额取整和跨源精度限制。未使用收盘价乘成交量代替成交额。

## 前向诊断的采用边界

原严格采集与腾讯修复采集均保留失败状态，零来源失败的完整池门槛没有放松。在尚未查看任何排名或未来收益时，`0057374`单独登记来源可得子样本诊断，随后才评分；不把它计为主验证的完整观测期。

{diagnostic['feature_eligible']}只通过原冻结的历史长度／流动性／数据校验，asr与Ridge均使用同一份float32因果66特征。两份完整排名与各前20已保存，前20交集{diagnostic['top20_overlap_count']}只。**交集、分数和排名都不是胜率，也不能据此选择赢家。**

| 交易所 | 请求候选 | 成对来源可得 | 来源失败 | 可评分 |
| --- | ---: | ---: | ---: | ---: |
| 沪市 | {counts['sh']['requested']} | {counts['sh']['source_success']} | {counts['sh']['source_failed']} | {counts['sh']['feature_eligible']} |
| 深市 | {counts['sz']['requested']} | {counts['sz']['source_success']} | {counts['sz']['source_failed']} | {counts['sz']['feature_eligible']} |

数据失败具有来源与顺序偏差，该子样本不能代表全市场。全部失败代码和排除原因见原[逐股结果](../reports_v3/asr_v53/tencent_forward/{DAY}/outcomes.json)。未更换因子、未重训模型；固定2026年7月旧权重在原测试窗结束之后的新输入上诊断，腾讯复权构造与历史Sina因子输入不同。

## 可复核的证据

`daa2994`先冻结首轮实现及170项测试，再采集；`05beaaa`先冻结独立腾讯路线及173项测试，再采集；`0057374`先冻结单独诊断规则，再生成分数。日期仅接受上海当日15:10后，同时核对提供方时钟及基准最新日。旧11月2日排名没有被附实时价格冒充新信号。

173项离线测试通过。独立审计逐股重核原始价格、成交量、成交额和全部合格特征，重新计算双模型分数／排序；{verified['old_files_preserved']}个历史文件指纹保持，含83旧输出、56历史权重及bundle。未独立外部时间戳认证或券商对账。本轮没有重做历史CSV／Decimal、18账户未来扰动或市场回放，其最近通过版本仍为v50。

原始HTTP／标准化行情／特征位于ignored的`data_research/asr_v53/`，Git提交其来源路径和指纹及公开排名／审计结果；新克隆没有这些缓存与历史模型，不能仅凭仓库完整复现本机运行。离线实源样本测试同样需要这些已留存响应。

## 下一步

优先解决来源稳定性和同日入库时钟，保留每次失败；只有来源与完整候选覆盖合格的当日留证才计入主验证，禁止将旧日数据在次日补写为当时已有信号。子样本诊断单列，继续冻结asr／Ridge，不把缺失股票静默移除或按盈亏重选。

未来按事前协议记录至少120交易日，主比较使用每5个基准交易日的非重叠队列，信号后下一交易日开盘入场、随后第六个基准交易日开盘观察5日窗口。尚无任何未来收益观测；停牌、涨跌停、权益、税费和结算缺口不能用临近价格替代。完整交易胜率仍须真实可执行及结算证据，120日也不自动证明有效。

[汇总](../reports_v3/asr_v53/summary.json) · [独立核验](../reports_v3/asr_v53/tencent_capture_verification.json) · [asr诊断前20](../reports_v3/asr_v53/diagnostic_forward/{DAY}/asr_top20.csv) · [Ridge诊断前20](../reports_v3/asr_v53/diagnostic_forward/{DAY}/ridge_top20.csv)。
'''
    with (ROOT/REPORT).open('x') as f:f.write(text)
    section=f'''## 2026-11-13：asr v53完成批量来源核验与前向子样本诊断

{second['name_eligible_requested']}个主板非风险简称候选全部尝试；东方财富成对来源{first['source_success']}只、失败{first['source_failed']}，独立腾讯路线{second['source_success']}只、失败{second['source_failed']}。两条完整池采集均保持失败状态。在首次评分前单独冻结来源可得子样本诊断，{diagnostic['feature_eligible']}只共同输入同步输出asr／Ridge，前20交集{diagnostic['top20_overlap_count']}只；分数不是胜率，子样本不能代表全市场。本轮1252只可评分证券全部来自沪市，深市1420只候选来源均失败。

173项测试、原始来源／特征／双排名重算与{verified['old_files_preserved']}文件保全通过。旧模型、12确定性及6条件账户保持，最近市场回放仍v50；没有未来收益、调参或胜率提高证据。合格胜率及全历史净指标null，保持`PAPER_ONLY_BLOCKED`。下一步解决同日来源覆盖，再累积冻结前向证据。

[本轮报告]({REPORT}) · [摘要](reports_v3/asr_v53/summary.json) · [诊断协议](research/asr_v53_diagnostic_capture.json)。

'''
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        path=ROOT/name;old=path.read_text();title,body=old.split('\n\n',1)
        linked=section if '/' not in name else section.replace(']('+REPORT,'](../'+REPORT).replace('](reports_v3/','](').replace('](research/','](../research/')
        path.write_text(title+'\n\n'+linked+body)
    readme=ROOT/'README.md';old=readme.read_text();history=old[old.index('## 历史v10'):]
    readme.write_text('# asr：A股主板短线量化研究\n\n'+section.replace('## 2026-11-13：','## 最新进展：')+history)
    path=ROOT/'reports_v3/validation.json';validation=json.loads(path.read_text())
    validation['prior_latest_research_before_v53']=validation['latest_research']
    validation['latest_research']='asr_v53_prospective_source_trial'
    validation[validation['latest_research']]=summary
    path.write_text(json.dumps(validation,ensure_ascii=False,indent=2)+'\n')
    protocol=dict(phase='v54-registered-only-source-reliability-and-future-capture',registered_at=datetime.now(timezone.utc).isoformat(),
        registered_only=True,prior_summary_sha256=sha(PUB/'summary.json'),capital_cny=200000,short_term_cap_fraction=1,
        priorities=['Audit source availability/update clock and failure identities; choose any new bounded source trial before requests, never by scores or PnL.',
            'Preserve both failed full-pool trials and separately labelled source-available diagnostic; do not count it as a complete primary cohort.',
            'Only current date after15:10 and same-session source proof; no retroactive labels/signal dates or synthetic factor carry-forward.',
            'Capture frozen asr/Ridge same-input observations; retain coverage and missing/execution unknowns before any future performance measurement.',
            'No factor changes or winner selection from observed history; new candidate models need new preregistration and untouched later validation.'],
        status='PAPER_ONLY_BLOCKED',new_source_collected=False,new_market_replay=False,qualified_win_rate=None,whole_history_net_metrics=None)
    exclusive(ROOT/'research/asr_v54_next_step_protocol.json',protocol)
    print('PUBLISHED',REPORT,'candidates',diagnostic['feature_eligible'])


if __name__=='__main__':run()
