# 沪深主板量化研究报告

最新入口为[asr v10退出与权益证据](../docs/asr-exit-action-evidence-2026-11-06.md)、[本轮摘要](asr_v10/summary.json)、[原文审计](asr_v10/evidence_audit.json)。全12账户／50到期未平批次／12证券已纳入；旧扩展池有95组已公告整理期内入场记录，旧49.68%不能当作完整风险排除后的胜率。732持仓相关权益事件中19原文核验、713待核验、22缺登记日；实际回收和完整实股结算仍未知，未产生新胜率。158项离线测试通过，原账户／模型与旧完成关系保留。

上一轮冻结结果为[2026-11-06全候选范围验证](../docs/asr-full-market-validation-2026-11-06.md)、[当前完成证据](asr_v9/full_market_completion.json)、[全部12组账户](asr_v8/all_accounts.csv)与[独立审计](asr_v8/independent_audit.json)。3490个候选均有结果，3414只取得来源，截止日2860只可评分；原66因子／56历史权重冻结，未重训。扩展池asr5bp闭合净胜率49.68%，2026为35.51%、账户当年−35.75%；10个到期未平真实回收未知。完整PIT与实股结算仍阻断，150项离线测试通过。

asr_v8/source_complete_subset保留原1000只中间池；asr_v9/settlement_bridge.json和settlement_audit.json是该旧中间池24组局部实股事件演算，不能当作新全量池真实结算。asr_v8/full_market_gate.json保留的是历史未完成阻断，当前完成关系见full_market_completion.json；严格交易资格继续阻断。原始来源／历史权重及完整账本不随Git分发。

以下为此前[长历史研究](../docs/time-range-validation-2026-11-04.md)、[机器证据](time_extension_v4/evidence_summary.json)与[模型状态](../MODEL_STATUS.md)。原池599股行情2010—2026，滚动评估2013—2026，28个半年窗口；20万元情景、100%短线仓位上限，3／5日单笔持仓。

time_extension_v4保存30组连续账户、56组逐年账户、68组MA60过滤账户及三份审计；154个账户、607个输出指纹均通过内部勾稽，68项离线测试通过。5日LightGBM K20净胜率51.52%，Ridge50.15%；2026独立年度仍亏11.35%，MA60主要降低平均仓位与回撤，未证明提高胜率。

当前股票池有历史选择／幸存者偏差，历史ST／PIT、真实权益、逐年费率尚未补齐，资格继续阻断。diagnostic指标不是未来胜率、实盘承诺或自动委托许可。原始行情与完整账本在本地忽略目录，Git仅保存摘要、来源指纹、原股票池及五份最新实验模型。

iteration_v1与iteration_v2_100pct保留此前50%／100%研究。expansion_v3保留用户澄清前的新增股票及概率层附加实验，不作为扩大时间的主要证据。validation.json旧metrics保留为存档并受backtest_validity约束；新时间研究单独登记，不能混合旧执行口径。历史v3旧38.22%／53.45%等收益需要纠错重放，不能继续作为模型有效性结论。
