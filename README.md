# asr：A股主板短线量化研究

## 研究已结束（2026-12-18）

ASR 的 A 股主板短线量化研究已结束。此仓库公开保存源码、模型、验证记录和本地筛股客户端，供查阅和复现。前瞻模拟最后记录了 8 个交易日，预注册观察门槛为 120 个交易日。

- [2026 年 12 月 10 日四模型收盘审计](reports_v3/asr_batch_current/2026-12-10/audit/verification.json)
- [2026 年 12 月 14 日筛股报告](reports_v3/asr_screen/2026-12-14/筛股结果.md)，于 12 月 15 日补采重算
- [最后一份前瞻进度报告](reports_v3/asr_forward_afterclose/2026-12-04/prospective_net_progress.json)

在仓库根目录使用 Python 3.12 启动本地客户端。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-data.txt
.venv/bin/python -m webapp --host 127.0.0.1 --port 18765
```

打开 <http://127.0.0.1:18765/> 查看最近封存的收盘排名。客户端使用仓库内的排名快照。完整复现需另行准备原始行情缓存和各研究阶段引用的证据文件。

以下为研究期间的历史记录。

## 最新进展（2026-12-01）

asr 可用于盘后筛股和模拟盘。12 月 1 日盘后审计覆盖 3,054 只沪深主板候选，其中 3,053 只有有效日线，另 1 只经上交所记录和发行人公告证实自开盘起停牌。四个模型在同一批 2,817 只股票上完成评分。按预注册计划已观察 5 个交易日，门槛为 120 个交易日。 [收盘审计](reports_v3/asr_batch_current/2026-12-01/audit/verification.json) · [前瞻进度](reports_v3/asr_forward_afterclose/2026-12-01/prospective_net_progress_with_model_metrics.json)

首批 3 日模拟组合在 11 月 26 日买入，12 月 1 日开盘退出。四个模型和三档滑点的 12 组组合全部结清，独立审计核对了 231 笔买入和 231 笔卖出。按 20 万元本金和单边 10 个基点滑点，原版 asr、Ridge、v58 排序模型和去上涨日比例候选的扣费后收益分别为 +12.854%、+13.096%、+10.339%、+10.040%。同一信号日的 1 日组合已于 11 月 27 日结清，原版 asr 扣费后收益为 −0.584%。 [开盘核查](reports_v3/asr_forward_opening/2026-12-01/prospective_open_pair.json) · [3 日结算](reports_v3/asr_forward_afterclose/2026-12-01/prospective_open_pair_paper.json) · [独立审计](reports_v3/asr_forward_afterclose/2026-12-01/prospective_open_pair_accounting.json) · [1 日结算](reports_v3/asr_forward_afterclose/2026-11-27/prospective_open_pair_paper.json)

asr 的免费原价日线按 TickFlow 批量、AKShare 东方财富、腾讯、新浪、BaoStock 的顺序取数。超时后回收工作进程并切源，备用源的日线须覆盖所需交易日。将 11 月 23 日和 24 日各自封存的 TickFlow 与腾讯行情截到同一天后，3,048 只股票约 138 万条日线的未复权开高低收与新浪复权因子一致。四个冻结模型对 2,831 只共同入选股票的评分和前 20 名顺序一致。 [取数入口](asr_session_market_data.py) · [切换复测](reports_v3/asr_required_session_probe/2026-11-25/verification.json) · [全池来源对照](reports_v3/asr_required_session_probe/2026-11-25/full_pool_overlap.json)

四个模型在 1、3、5 日持有期共同结清了 422 个历史信号日。按单边 10 个基点滑点，5 日持有期原版 asr 的平均净收益为 +0.237%，盈利比例为 54.03%。移除上涨日比例的候选分别为 +0.291% 和 54.27%。盈利比例的配对置信区间跨过零，当前用于盘后筛股和模拟盘。 [历史对照](reports_v3/asr_v355/summary.json) · [配对不确定性](reports_v3/asr_v355/conditional_block_bootstrap.json)

在同一批 422 个信号日上，单边滑点从 5 个基点提高到 20 个基点时，原版 asr 的 5 日平均净收益从 +0.324% 降至 +0.063%，移除上涨日比例的候选从 +0.378% 降至 +0.117%。单边 20 个基点下，两者的 1 日和 3 日平均净收益均为负。 [跨成本对照](reports_v3/asr_v355/paired_costs.json)

每个历史窗口独立使用 20 万元。本次核查的 668 个相邻 5 日窗口中，原版 asr 在单边 10 个基点下有 109 次下一窗口模拟买入时，上一窗口到同日收盘仍有持仓。另有 69 次缺少可核验的上一窗口持仓。[持仓重叠核查](reports_v3/asr_v351/window_overlap_audit.json)

连续账户按 20 万元本金、100% 仓位上限、每 5 个交易日更新排名，比较四个冻结模型在 1、3、5 日持有和单边 5、10、20 个基点滑点下的 36 组情景。卖出释放的现金可用于下一批买入，受阻仓位继续占用额度。2013 年精确回放在 5 月 24 日后遇到大北农转增碎股分配缺口。按两种可能的整数股数量模拟，并以 BaoStock 零成交及新浪原价缺档作为 000690 当日未成交的依据，补入科冕木业和万科 A 的现金分红及税务条款后，两种情景的完整回放共同可核算到 2014 年 11 月 27 日。每种零碎股份分配情景均核对了 36 组账户、180 个回放产物和 142,842 笔模拟成交。雅戈尔的停复牌公告与 BaoStock 的 22 个零成交交易日相符。盛和资源 7 月 9 日和 10 日按 BaoStock 零成交及 AKShare 东方财富原价缺档模拟无成交。000690 与盛和资源的同期停牌原文仍待核实。 [精确结算断点](reports_v3/asr_continuous_accounts_2013_payouts/summary.json) · [向下取整情景](reports_v3/asr_continuous_accounts_2013_june_2014_march_2015_qunxing_meisheng_meisheng_mixed_floor/summary.json) · [向上取整情景](reports_v3/asr_continuous_accounts_2013_june_2014_march_2015_qunxing_meisheng_meisheng_mixed_ceiling/summary.json) · [雅戈尔停复牌证据](reports_v3/asr_continuous_2013_vendor_no_trade/youngor_january_2014.json) · [后续无成交与复牌证据](reports_v3/asr_continuous_2013_vendor_no_trade/march_april_2014_opening_intervals.json) · [5 月停复牌证据](reports_v3/asr_continuous_2013_vendor_no_trade/may_2014_two_opening_intervals.json)

基于已核验的成交和资金账本，追加发行人停牌证据后，两种零碎股份分配情景均可核算到 2014 年 11 月 21 日。每种情景复核 36 组账户和 180 个账本产物。仅追加停牌日证据的复核程序已与完整回放对照。含新增分红和税费的完整回放正在运行。 [向下取整复核](reports_v3/asr_continuous_halt_reaudit/december_kemian_nanfang/floor.json) · [向上取整复核](reports_v3/asr_continuous_halt_reaudit/december_kemian_nanfang/ceiling.json) · [复核程序验证](reports_v3/asr_continuous_halt_reaudit/verification.json)

从 2025 年 1 月 3 日至 2026 年 10 月 23 日，36 组连续账户完成 435 个共同交易日的历史回放，核对了 120,235 笔模拟成交。按 5 日持有、单边 10 个基点滑点，原版 asr、Ridge、v58 排序模型和去上涨日比例候选的累计估值收益分别为 −34.05%、+26.74%、−32.20% 和 −22.75%，最大回撤分别为 −50.71%、−39.65%、−46.84% 和 −46.18%。86 个完整五交易日净值窗口中，原版 asr 有 40 个上涨，Ridge 有 53 个上涨。 [连续账户审计](reports_v3/asr_continuous_accounts_2026_october_fifth/summary.json) · [五交易日净值对照](reports_v3/asr_continuous_accounts_2026_october_fifth/nav_block_comparison.json)

比较原版 asr 和 Ridge，2013 年 1 月 4 日至 2014 年 11 月 21 日的审计区间内，原版 asr 在 1、3、5 日持有期与单边 5、10、20 基点的九种组合中累计估值收益均较高。2025 年 1 月 3 日至 2026 年 10 月 23 日，Ridge 在这九种组合中累计估值收益均较高。两段历史结果支持按既定前瞻方案继续比较四个冻结模型。 [早期账本](reports_v3/asr_continuous_halt_reaudit/december_kemian_nanfang/floor.json) · [近期账本](reports_v3/asr_continuous_accounts_2026_october_fifth/summary.json)

历史名单用 BaoStock 核对信号日的证券代码和交易状态。补采后 672 个核验日期都取得完整响应，已评分证券均在当日名单内且交易状态正常。深交所简称变更表覆盖 705,300 条深市评分中的 701,617 条，已匹配记录未发现 ST 或退市整理简称冲突。上海试点独立核读 47 份发行人公告中的风险警示生效日期。5 月补查归档 37 份沪市风险警示公告，从其中 7 项原文确认日期或持续状态，覆盖的信号日未见评分冲突。完整历史资格仍待核验。 [5 月公告核查](reports_v3/asr_pit_20261124/shanghai_may_risk_primary_review.json) · [历史名单对照](reports_v3/asr_lifecycle_signal_date_membership/full_rechecked.json) · [深市评分状态核对](reports_v3/asr_pit_20261124/scored_risk_status_crosscheck.json) · [沪市公告试点](reports_v3/asr_pit_20261124/shanghai_april_risk_pilot.json)

前向入口按已封存基准和预注册持有期确定到期组合。用 `plan` 预览预计到期日，用 `collect_parallel_openings` 在交易时段并行采集腾讯和新浪并核验两份报价。重试时沿用已完成的同日采集。盘后行情封存后用 `finish` 核算成交、费用和权益风险并更新进度。在连续核验的下一交易日重新尝试退出到期未能卖出的持仓。 [开盘采集](research/collect_parallel_openings.py) · [计划和盘后核算](research/run_prospective_openings.py) · [前向协议](research/asr_forward_net_comparison_20261125_execution_halts.json)

跨年运行读取上交所年度休市公告。公告发布后，用 `python -m research.archive_exchange_calendar 2027 data_research/asr_exchange_calendar/2027` 保存原文及日期摘要。日历会复核原文的哈希和日期，公告缺失时等待交易所发布。 [2026 年交易日核查](reports_v3/asr_exchange_calendar/2026_official_audit.json)

## 历史 asr v59 全滚动窗口对照

本轮将已冻结的v58排序配方放入2013—2026年28个原滚动窗口，覆盖3374只曾可评分股票、1412441行共同输入。全部28窗原asr树结构复现，原asr／Ridge评分对齐；最后排序模型与v58一致。先封存评分再读取报价，305项测试及全部目标独立重算通过。

669个成熟队列中451个三方报价齐备，候选均值高于asr为222次、高于Ridge为218次；这是条件比较次数，不是交易胜率。218个成熟队列未解，全期／年度主均值均null，没有稳定优于原asr的证据。新增327个缺失证券日期证据清单，旧599归档不能补齐；未改参数或升级模型，保持`PAPER_ONLY_BLOCKED`。

[本轮报告](docs/asr-v59-all-fold-retrospective-2026-11-13.md) · [摘要](reports_v3/asr_v59/summary.json)。

## 历史v10退出与权益证据进展

v10阶段：**asr v10退出与权益证据补充完成，完整真实结算仍未完成**。已核验全部12只到期未平证券的退出公告，并发现旧扩展池在已公告的退市整理期内仍有95组入场记录（跨模型／成本重复对照）；其中5bp asr有14笔、5笔到期未平。因此旧49.68%只保留为诊断指标，不能当作完整排除风险证券后的胜率。

224只权益补采后，持仓相关目录732个事件，19个有原文核验、713个待补证、22个缺登记日。全部50个到期未平批次实际回收仍未知；新增6个每1000实股税款／碎股算术示例，不冒充真实账户结算。原12账户／41结果／56历史模型保持，158项离线测试通过；没有新胜率或模型升级。

[本轮报告与下一步](docs/asr-exit-action-evidence-2026-11-06.md) · [完成范围及未解缺口](reports_v3/asr_v10/summary.json) · [证据审计](reports_v3/asr_v10/evidence_audit.json) · [原文事实](research/asr_v10_reviewed_evidence.json)。

## 上一轮全候选范围冻结模型验证

上一轮：**3490个候选全量采集及冻结asr／Ridge同步验证已完成**。3414只取得来源，75只评估前退出，1只空价格失败；截止2026-10-23有2860只可评分，覆盖2013—2026的3350个交易日。

**扩池没有提高旧模型表现。** 同条件5bp，原599只asr净胜率51.43%，扩展池49.68%；扩展池2026胜率35.51%、账户当年收益−35.75%、全期最大回撤−56.34%。另有10个到期未平批次，真实回收未知。未改因子／参数、未重训或升级；完整PIT和实股结算仍阻断，以上均为历史诊断。

[完整比较与下一步](docs/asr-full-market-validation-2026-11-06.md) · [全部12组账户](reports_v3/asr_v8/all_accounts.csv) · [独立审计](reports_v3/asr_v8/independent_audit.json) · [当前完成证据](reports_v3/asr_v9/full_market_completion.json)。150项离线测试通过，12组账本及原数据／模型指纹审计通过。

本地缓存筛选：`.venv/bin/python asr_screen_v8.py --model asr`（或`--model ridge`）。含完整来源和缓存校验约8.6—11.8秒，只输出2026-10-23历史排名；Git不含完整原始行情和56份历史权重，新克隆须自行具备缓存。原1000只中间池输出保留，当前共享特征manifest属于全量池；旧full_market_gate为当时未完成的历史记录。

## 上一轮 v9 来源与局部实股现金评估

最新进展为 **asr v9 来源恢复与实股现金评估**：单连接状态接口恢复，继续串行补齐；固定上一轮全部12组账户，定位584个已观察持仓权益事件，571个待核验。24组实际持股数量的事件演算及独立现金审计通过，其中3组旧账本盈利变为实股事件亏损。

**没有新模型胜率或升级。** 这24组是局部会计对照，完整PIT／退出风险／权益和费率仍阻断真实现金连续账户。原模型与v8的全部预测／回测结果不变；150项离线测试通过。[本轮报告](docs/asr-v9-physical-settlement-2026-11-05.md) · [现金审计](reports_v3/asr_v9/settlement_audit.json) · [串行来源检查点](reports_v3/asr_v9/source_checkpoint.json)。

## 上一轮 v8 扩大股票池诊断

实现提交：`125f57497d397ae272c1d1bd136aa74abcce402b`。由后续文档提交登记，不改变模型、数据、预测或账户结果。

最新进展为 **asr v8 扩大股票池并同步验证原模型**：目标3,490个历史主板代码，价格覆盖3,412只；完整状态尚未齐，已完成事前固定的原599＋新增401只中间池，以及asr／Ridge同步12组回放。

**扩池没有证明提高胜率。** 相同5bp成本下，asr从原599的51.50%变为中间1000的50.82%；2026扩池asr连续账户收益−37.00%。1,000只是来源可得性中间样本，不能称为全市场或实盘胜率。完整PIT／实际权益结算继续阻断，冻结生产模型未替换。

[本轮结果与局限](docs/asr-v8-expanded-universe-2026-11-05.md) · [全部12组账户](reports_v3/asr_v8/source_complete_subset/all_accounts.csv) · [独立审计](reports_v3/asr_v8/source_complete_subset/independent_audit.json) · [全量入口阻断](reports_v3/asr_v8/full_market_gate.json)。139项离线测试通过；缓存筛选入口`asr_screen_v8.py --source-complete-subset --model asr`约5秒，只输出2026-10-23历史快照。原始缓存不在Git，新克隆须先具备报告列出的数据与历史模型。

## 上一轮 v7 历史身份与结算

最新进展为 **asr v7 历史身份与日终净额结算**：3,490 个身份候选、3,350 日区间统计、两条公告核实的换码链；优先核验原模型持仓的 13 个权益差异事件，新增实股 T+1／税务日终净额 FIFO 账本。14 个现金事件、28 组会计演算及 109 项离线回归通过，原模型／行情／回测输出保持指纹。

**完整 PIT 与真实结算资格仍未通过，没有新的合格胜率。** 487 个原持仓潜在事件中仍有 474 个待原文核验，全市场行情／历史风险、送转／配股及部分历史税费仍有缺口。[本轮报告](docs/asr-v7-lifecycle-settlement-2026-11-05.md) · [独立审计](reports_v3/asr_v7/integrity_audit.json) · [模型状态](MODEL_STATUS.md)。

## 上一轮 v6 数据与结算

v6 阶段为 **数据与结算第一阶段**：免费 ST 来源最终 603／604 股非空，原 599 股全部返回；原池 173 万余个股日中识别 16,492 个 ST 股日，2 条原价冲突隔离。保留全主表证券生命周期候选与历史名称证据，新增实股／现金／应收／红利税独立账本，完成一个官方公告事件演算；87 项离线回归及原数据／模型不变审计通过。

**完整 PIT 与权益资格仍未通过，尚未产生新的合格胜率。** 早期非 ST 证据、换码／退市整理、当前市值选样偏差、送转／配股和历史费率仍待补；本轮没有训练模型或替换旧执行器。见[本轮数据与结算报告](docs/asr-v6-data-settlement-2026-11-05.md)、[逐年覆盖](reports_v3/asr_v6/coverage_by_year.csv)、[完整性审计](reports_v3/asr_v6/integrity_audit.json)。

## 上轮因子与开源基准验证

模型统一称 **asr**。本轮按事前登记方案，把原asr与三组因子扩展、两个Qlib Alpha158改编基准、固定随机候选放进同一套2013—2026回测，完成140份拟合、119组账户；75项离线测试和119组账本/504份输出审计通过。

**没有发现净胜率提高的证据。** 原asr为51.52%，五个挑战者51.23%—51.37%；2026各挑战者账户收益也差于原asr。部分配置长期收益更高，但不因此替换生产模型。20万元情景、100%短线上限、K20、5日固定持仓；历史ST/PIT、选择偏差、实际权益和费率仍阻断资格，全部市场结果为diagnostic，尚无可核实的实盘差距。

[本轮完整结果与最近年度比较](docs/asr-v5-results-2026-11-05.md) · [全部119组指标](reports_v3/asr_v5/all_accounts.csv) · [GitHub新项目/涨星/许可核查](docs/github-quant-review-2026-11-05.md) · [实验契约](research/asr_v5.json) · [模型状态](MODEL_STATUS.md)。冻结旧生产bundle未替换；下方均为相应阶段的历史记录。

## 模型迭代研究与评估纠错（2026-11-04）

本轮按《A股主板超短线量化研究方案》核查了模型目标、回测及成交时钟，修正“开盘仓位读取当天收盘估值”和“测试候选按未来标签是否存在筛选”两条路径。当前53项离线测试通过；**旧validation.json中的绩效数字只作存档，必须纠错重放，不能据此证明模型有效或比较LightGBM与Ridge优劣**。冻结模型和原排名没有覆盖，尚未重训或测出新的市场净胜率。

具体发现、优先实验、成本与独立检验方案见[优化研究](docs/model-iteration-research-2026-11-04.md)；12组首轮实验及50%资金约束登记在`research/iteration_contract_v1.json`。该文件是研究契约，不是已运行的优化器。免费历史ST、完整行情/权益及旧逐笔账本仍需补齐；本轮不把4只股票的抽样数据作为模型优化证据。

## 历史参考资料核查（2026-11-04）

新增`reference_audit.py`，读取已采集、指纹一致的参考快照，保留当前及退市证券、历史简称独有的旧代码，并生成指定日期的身份/名称证据。沪市退市表补存上交所原始A股证券代码、股票类型和日期，避免用公司代码混合A/B股记录；仍不将退市日期当作最后交易日。

```sh
.venv/bin/python akshare_ingest.py --references --timeout 40
# 将目录替换为上一步输出的cache_directory
.venv/bin/python reference_audit.py \
  --snapshot data_akshare/20261104T160654_22caca \
  --dates 2021-01-04,2022-05-05,2022-05-06,2023-06-28,2024-04-26,2024-12-31,2026-11-03
```

本次形成3,489个证券身份候选、4,811条深市主板名称事件，7个核查日共24,423行证据；`sz000022`、`sz000043`的上市/退市身份仍待补。名称表连续不证明事件完整，所有逐日证据的`backtest_eligible`均为false，不能将`normal_name`视为已核实历史非ST。完整结果见`reports_v3/reference_audit.json`及[核查说明](docs/reference-audit-2026-11-04.md)。新克隆仍需自行采集原始快照，Git不包含完整数据缓存。11月3日行情抽样摘要另存为`reports_v3/akshare_connection_2026-11-03.json`；`akshare_connection.json`表示最近一次采集。

## 当前入口（2026-11-03）

- 新增`akshare_ingest.py`，可独立下载未复权日线、当前上市/退市名单、深市历史简称变更、交易日历、风险警示公告和停牌参考资料。原始采集结果位于被Git忽略的`data_akshare/`，可提交的来源摘要位于`reports_v3/akshare_connection.json`。
- 现行`source_router_v3.py`增加AKShare回退客户端；股票仍为东财未复权原价，沪深300明确使用腾讯指数接口。AKShare和直接访问东财/腾讯共享底层来源，不算新的独立交叉佐证。
- 各行历史来源、手/股单位、请求截止日、失败和查询超时均记录；日更新仍要求命中目标日。参考表只是访问时点快照，不能当成完整历史股票池。公告仅是待核对证据，不自动将“申请撤销”或空查询结果认作正常状态。
- 本会话确认的主板范围、1/3/5日研究持有期和总资产50%超短线资金上限见`docs/SESSION_CONTEXT.md`。当前接入只新增数据能力；旧模型和旧验证报告不代表已按这些新研究约束重新回测。
- 本机真实采集抽样与回归结果见`MODEL_STATUS.md`。完整历史ST/PIT状态仍未解决，模型状态继续为`PAPER_ONLY_BLOCKED`。
- Git仓库按设计没有历史行情和冻结股票池缓存。新克隆不能直接恢复旧服务器的完整评分任务；先用以下入口采集和质检，不能把抽样数据替代原有600只冻结池后沿用旧验证结论。

```sh
# Python 3.12；仅数据采集不需要安装LightGBM
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-data.txt
.venv/bin/python akshare_ingest.py --references \
  --symbols sh600000,sh600200,sz000004,sh600117,sh000300 \
  --start 2021-01-01 --end 2024-12-31 --announcements \
  --suspensions 2024-04-26 --timeout 30
```

各次运行独立保存快照、查询范围、行数和文件指纹。参数日期晚于最近已完成交易日时，在摘要中记录实际截断日。默认不采全市场、不训练、不生成排名。旧更新路径使用新浪历史HFQ乘数和原有流动性下界；新增的真实成交额只进入独立数据缓存及来源回执，尚未改变模型特征口径。

若需在Apple Silicon上运行完整旧模型回归，LightGBM 3.3.5需本地无OpenMP构建。本次验证使用：

```sh
uv pip install --python .venv/bin/python 'cmake>=3.20,<4' wheel setuptools
PATH="$PWD/.venv/bin:$PATH" uv pip install --python .venv/bin/python \
  --no-deps 'lightgbm==3.3.5' --config-settings=--build-option=--nomp
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python test_release_v31.py
```

以下v3.1和v2记录保留作为历史说明，不表示新克隆中存在旧数据缓存、旧调度环境或账户持仓。

## 当前入口（2026-11-02）

- 现行数据入口：`data_refresh_v31.py`，新浪未复权原价优先，失败或日期滞后时回退腾讯`day`、东财`fqt=0`。每次刷新历史HFQ因子，不能将前复权价格当原价拼接。
- 今日恢复目标日为2026-10-30：600/600同日历史，589只评分，新浪596、腾讯4；股票池排除规则和冻结模型不变。
- `automation_runner.py morning` 包含一次有限上游恢复；08:30漏启动不再直接让08:50必然失败。系统触发是否稳定仍需实测，不能由代码保证。
- 15:20主更新，15:50/16:10最多两次条件重试，已成功则不重复下载；16:30验证，16:45检查候选状态。
- 测试：`python3 test_release_v31.py`，23项通过、模型指纹不变。见`MODEL_STATUS.md`、`CHANGELOG.md`和`reports_v3/test_results_source_v31.json`。
- `reports_v3/validation.json`的样本外绩效仍是旧的已披露研究回测，没有因换源重算或升级交易资格。原有v1/v2脚本保留作历史参考，不是当前调度入口。
- 原始行情、因子下载明细、账户持仓及凭据不提交GitHub；只提交源码、模型和摘要审计。以下v2内容是历史交付记录。

## 历史v2交付状态（不代表现行数据状态）

- 免费实时盘口已接入，主板过滤、66特征、LightGBM训练、滚动验证和报告代码已建立。
- 计划股票池600只；东方财富后复权接口下载中途出现连接中断，当前只对成功缓存且历史足够的子样本训练，实际数量见报告。**不是全600只完成覆盖。**
- 正式`train.py`要求至少85%覆盖并有基准，否则停止。当前交付的是`research_cached_subset.py`强制研究模式，数据门槛不通过，目标权重为0，不给买卖指令。
- 旧腾讯前复权初测绩效已经作废，见`archive_invalid_qfq/INVALID.md`。不要引用该目录的收益数字。
- 后续需先补齐并质检历史数据，再完整验证；当前不能承诺免费接口能长期稳定提供数据。

## 当前定位

这是已经在本机运行训练、保存模型和生成报告的**研究/模拟系统**，不是自动交易系统，也不是已证明有效的荐股服务。LightGBM未通过首轮样本外门槛时，所有观察股统一标记“模型未通过验证，不提供买卖指令”。不因为用户希望得到交易信号而降低门槛。

项目目录：`/var/minis/shared/ashare_signal/`。

## 范围与数据

- 股票池：当前沪深主板非风险股，按当前总市值取前600只；**不是全主板覆盖**。排除创业板300/301、科创板688/689、北交所、B股，名称过滤ST、退市和上市初期标记。
- 历史：东方财富免费后复权日线，每只最多保留约1500条，并读取当时实际成交额。股票列表来自新浪免费网页接口。初版腾讯前复权历史在高分红股票早期价格接近零，百分比收益失真，初测已整体作废并隔离到`archive_invalid_qfq/`，最终回测使用后复权重新计算。
- 盘口：腾讯`qt.gtimg.cn`，读取最新价、时间戳、买卖一、涨跌停价、成交额等。成交量以手、价格以元、字段37成交额以万元转换。
- 免费网页接口没有稳定性、延迟或授权使用保证，可能限流、变更或停止。请遵守各提供方条款；不绕过登录或访问控制、不高频请求、不对外售卖原始数据。
- 实时盘口只做报价与可交易状态核对。**日频模型不会拿未完成的当天K线训练或推断。**日线在15:10以前排除当天。
- 观察页面是生成时快照，不会自动刷新。

## 模型与验证协议

- 算法：本机真实LightGBM 3.3.5，CPU单线程，关闭OpenMP。系统为Alpine aarch64，通过低优化原生构建适配，并非sklearn冒充。
- 特征：66个因果量价指标，包括收益/反转、均线、波动率、振幅、影线、成交量比、价量相关、RSI/ATR等。**不是完整Alpha158，不包含财务和可靠历史行业标签，不宣称行业中性。**
- 标签：当日收盘生成信号，预测次日开盘到5个交易日后开盘收益的横截面排名。分数、排名百分位都不是上涨概率，也不是预测收益率。
- 基线：同样时间协议的Ridge线性多因子。
- 滚动样本外：3个126交易日测试窗；每个训练窗最长756交易日。训练标签结束日必须严格早于测试首日，避免重叠标签泄漏。测试参数固定，不随机切分，不根据测试结果搜索最优参数。
- 初期缺失因子不使用未来回填；树模型直接处理缺失，线性基线只在训练集拟合中位数填补和标准化。
- 回测：每5交易日调仓，次日开盘成交，模拟20只，目标单股不超过5%。沪深300低于60日均线时总目标仓位降到50%。
- 成本：买入13bp、卖出18bp，作为佣金、滑点、冲击和卖出税费的组合假设，不是精确法定费率。
- 执行近似：停牌无开盘价不交易，开盘距前收+9.5%不买、-9.5%不卖，受阻仓位继续计价。最后一点包含假设清算成本。

## 不可忽略的验证局限

1. 当前股票池和当前市值选样，有幸存者和历史成分偏差；前向模拟与真正PIT历史股票池才能改善此问题。
2. 后复权保留价格比例，避免本次前复权现金分红扣减到接近零导致的收益失真；但供应商复权算法仍可能修订，不等于真正PIT历史数据库。
3. 无完整历史ST状态、精确涨跌停制度、逐笔排队、100股整手、最低5元佣金、现金分红入账/再投资的独立账本。
4. 当前股票池等权基准是每日再平衡的**毛收益**，不是扣费可交易组合；不能与策略净收益不加说明地比较。
5. 20只可能存在行业集中、风格暴露；模型并非严格的指数增强组合优化器。
6. 无完整交易所节假日日历。系统不跨多个工作日自动延用信号，还需用成交日期核对假期。
7. 无任何券商账户连接，不进行实盘交易，不自动发送委托。

## 使用

在本机已安装依赖，无需再安装。

```sh
# 查看刷新后的盘口与已有日频排名（不重训）
python3 /var/minis/shared/ashare_signal/signals.py

# 更新所有样本历史，用冻结模型评分，刷新报告
python3 /var/minis/shared/ashare_signal/update.py

# 仅用缓存日线评分，实时盘口仍请求
python3 /var/minis/shared/ashare_signal/update.py --cached

# 从最新股票列表、历史开始完整滚动验证并重新训练
# 这是CPU和网络较重的操作，并会更新股票池，请保留原始报告作版本比较
python3 /var/minis/shared/ashare_signal/train.py --refresh

# 运行安全测试
python3 /var/minis/shared/ashare_signal/test_safety.py
```

训练命令完成后，再运行`signals.py`生成当次HTML/Markdown报告。若未来安装环境变化导致LightGBM失败，应明确报错，不能静默换模型后沿用旧验证结果。

## 持仓输入

`positions.csv`初始只有表头，**并不代表知道你的真实持仓**。可按以下格式自行填入，不需要账号、密码或券商Token：

```csv
symbol,shares,average_cost,buy_date
sh600000,100,10.00,2026-10-20
```

这只是格式示例，不是买入建议。`buy_date`应使用YYYY-MM-DD；同一股票多批次持仓目前不能准确处理分批T+1，填入时应采用保守的最新买入日。没有资金规模时不计算下单股数，模拟权重不应直接当成个人仓位建议。

## 输出文件

- `reports/dashboard.html`：手机可查看的报告。
- `reports/latest_report.md`：文字报告与风控说明。
- `reports/signals.csv` / `signals.json`：观察排名、报价时间和阻断原因。
- `reports/validation.json`：样本外分窗、指标、门槛与局限。
- `reports/oos_equity_*.csv`：扣费模拟净值及基准。
- `reports/oos_predictions.csv`：逐日样本外预测，供复核。
- `reports/snapshots/`：每次盘口与信号快照，支持后续前向验证。
- `models/lightgbm.txt` / `bundle.joblib`：模型与特征列表。仅加载本项目生成的可信joblib，切勿打开来历不明的pickle/joblib文件。
- `reports_v3/README.md`、`fix_log.md`、`validation.json`：v3修复记录、完整覆盖绩效与未解决边界。
- `MODEL_STATUS.md`、`CHANGELOG.md`：当前模型状态、测试结果、正式交易进度和每次优化记录。

**未建立任何自动定时任务。**应用关闭后不会持续盯盘。若需要固定时间更新，应单独设置Minis调度，并在回报中标明失败/数据过期，不把旧报告当新信号。


## asr 历史精确结算

基于发行人公告、BaoStock 交易状态和原价行情的连续账户回放，两种碎股分配情景已核算到 2014 年 11 月 27 日。每种情景核对 36 组账户、180 个账本产物和 142,425 笔模拟成交。该区间属于历史诊断，未完成全历史 PIT/ST 覆盖或券商真实对账，胜率保持空值。 [历史摘要](reports_v3/asr_continuous_accounts_2013_june_2014_november_bestv_cash_floor/summary.json)