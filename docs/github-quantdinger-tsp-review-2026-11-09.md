# QuantDinger、tickflow-stock-panel 对 asr 的参考价值

核查日期：2026-11-09。结论：**两者都有工程参考价值；优先借鉴 TSP 的回测证据检查、有限因子检验与计算结构，QuantDinger 作为实验管理和运行监控的参考。没有同数据、同成交条件的证据证明它们的选股胜率高于 asr。**

本轮针对性阅读源码、测试和文档，未安装或执行第三方项目，未调用其 AI、行情付费服务或券商接口，也未运行第三方回测。取得 59 份源码／文档，全部按 Git blob SHA1 与固定提交的完整树逐一核对，并保存 SHA256；取得文件不等于完成全仓审计。[来源与指纹记录](../research/github-pair-audit-2026-11-09.json)。

## 1. 项目身份与适配判断

| 项目 | 本次核查版本 | 主要定位 | 对 asr 的价值 | 成本与边界 |
|---|---|---|---|---|
| [QuantDinger](https://github.com/OpenByteInc/QuantDinger) | `49d6b02be59380e238743d6f52435d7baf092c07`，提交于 2026-11-08；当次总 Star 13,638 | AI 交易工作台，策略合同、因子研究、参数搜索、模拟账户、监控 | 借鉴实验记录、训练／验证／盲测隔离、订单状态与对账 | 文档架构涉及 PostgreSQL、Kafka、Celery 等，整体引入成本较高；A 股真实结算闭环未核实 |
| [tick-stock-panel / TSP](https://github.com/shy3130/tick-stock-panel) | `b8303417f18124aa541e39949affee41968ad468`，提交于 2026-11-07；当次总 Star 7,354 | A 股研究面板，筛选、因子、回测、监控、API/MCP | 优先参考未来依赖检查、多重检验、受限搜索和列式计算 | 免费日线与更高档实时／分钟能力分开；默认执行和费用仍需对齐 asr |

用户所称 `shy3130/tickflow-stock-panel` 已重定向到 `shy3130/tick-stock-panel`。另有同名二次开发仓库，本次以上述原上游为准。总 Star 是当次快照，没有核实近期净增速度，不作为预测能力或可靠性排名。

许可方面，QuantDinger 根许可为 Apache-2.0，但[主 README 明确区分后端与 Vue／Mobile 的独立源码可用许可][qd-license]；本轮没有单独审计这两个前端仓库，不能把整个产品都称为 Apache 开源。TSP [根许可为 MIT][tsp-license]。未来移植具体代码时仍须保留适用许可和来源。

## 2. QuantDinger：值得借鉴流程，不能照搬验证结论

**因子分析与 asr 的持仓时钟有接近之处。** `factor_research.py` 默认持有 5 根，使用 `open.shift(-1)` 进入、`open.shift(-(holding_period + 1))` 退出，并提供 IC、RankIC、分组、换手、因子相关等诊断。[源码][qd-factor]。这些诊断可以帮助解释因子的作用，但其比例佣金／滑点计算不能直接代替 asr 的整手、最低佣金、历史税费和真实权益账本。

**参数进化的这条路径实际只有一折。** `build_walk_forward_plan` 虽然接受 `folds`，内部固定 `requested_folds = 1`、`effective_folds = 1`；[测试明确断言只产生一折][qd-fold-test]。它保留训练、验证、最终盲测的时间隔离，并非没有样本外验证；准确的理解是单次时间留出，不能当作 asr 多个历史窗口的替代。[切分实现][qd-fold]。

同一流程将各候选的折分数传入 PBO（回测过拟合概率），而 [PBO 函数只接受每候选至少 4 个分数的行][qd-pbo]；上述单折路径无法提供这些输入。因此“代码里有 PBO／DSR／Monte Carlo”不等于某次实验已通过有效统计认证。DSR 等可以作为后续研究线索，移植前须核对收益频率、试验次数、相关性及参考数值。[调用位置][qd-engine]。

**行情不能直接接替 asr 原价。** 已核查的 A 股日／周线腾讯回退请求 `adj="qfq"`，即前复权；这条路径不符合 asr 未复权成交价与独立权益结算的接口。[源码][qd-data]。前复权用于特征研究可以另行定义，但不能直接当作现金成交价格。腾讯／AKShare 回退也不自动构成独立上游佐证。

**支持历史成员格式，不等于附带完整历史资格。** 因子研究的成员面板支持有效起止日期；没有成员输入时默认全期可用，静态成员也会应用于整期。[成员实现][qd-members]。asr 仍须自行提供历史身份、ST／退市整理期和数据可得时点，不能仅因框架支持 PIT 格式就认定数据已满足 PIT。

**运行管理有价值，A 股实盘适配尚不足以确认。** 其订单意图、延迟／部分成交、账户事件和对账结构值得参考；主文档列出的传统券商适配为 IBKR、Alpaca，本轮没有核实 QMT 或国内券商通路。[README][qd-runtime-doc]。已读默认规则函数对非加密资产的兜底数量步长为 1，实际运行可以注入规则；这说明必须显式核对 A 股规则，不能据此断言所有路径都按 1 股交易，也不能假定已完整实现 A 股结算。[默认规则][qd-rules]。

适合 asr 的借鉴方式是：AI 提出结构化候选、固定版本和参数、记录失败实验、追踪模拟账户状态；由可复放代码决定研究资格和执行，不用今天的大模型知识反填历史决策。

## 3. TSP：更值得优先移植的研究工具

**第一项：从原始输入重算的未来依赖检查。** `evidence.py` 对抽样截点删除未来行情，或扰动未来行情，再重算历史信号及评分；面板路径还会重新准备特征。发生差异时重复原输入，以区分未来依赖与非确定性。相应测试包含 `shift(-1)` 泄漏、空比较、重算失败和非确定性情景。[实现][tsp-evidence]、[测试][tsp-evidence-tests]。

这对 asr 的增量价值，是把已有的局部因果性测试、数据指纹及账本审计，扩展到“原始数据 → 特征 → 模型评分 → 资格筛选 → Top20”的完整重放。对冻结模型的检验应固定权重和归一化状态；若检查训练流程，还必须按历史截点重新训练并核对标签成熟时钟。两类检查不能混成一个结论。

边界也很明确：TSP 日线检查最多抽取 3 个截点，属于抽样检查；它不能证明历史 ST、行业表、供应商事后修订或整个股票池已经满足 PIT。项目文档也明确说明，输入指纹不等于原始数据备份。[证据说明][tsp-evidence-doc]。asr 需要同时保留数据版本及资格证据。

**第二项：限制因子搜索造成的假发现。** `stats_v2.py` 实现 Newey–West HAC、BH-FDR、期望最大 Sharpe、DSR／PSR，适合参考如何处理重叠标签和多个候选的显著性。[统计源码][tsp-stats]。这类统计辅助判断样本证据，不能解释为未来净盈利概率；需要记录所有尝试，包括 AI 生成后被放弃的候选，而非只记录最终赢家。

`mining.py` 提供有限试验预算、内外层验证、按交易标签切分和训练目标日期截断。[配置][tsp-mining-config]、[切分及成熟时钟][tsp-mining-folds]。本轮核实了这些实现，但未跑完整挖掘／发布流程，也未证明所有路径的 embargo 执行或默认阈值适用于 asr。另一个普通 `walkforward.py` 使用自然日 `timedelta`；不能把其中的 252／63 直接解释成交易日。[普通滚动实现][tsp-calendar]。

**第三项：计算架构和只读研究面板。** Polars／Parquet、行情矩阵、共享缓存与 Numba，适合参考全市场特征和筛选的组织方式。[矩阵][tsp-matrix]。其 Numba 并行入口还用进程内锁避免特定线程运行时并发冲突，[并非无限增加并发][tsp-numba]。本轮没有做同机性能基准，不能把宣传速度当作 asr 的可实现加速倍数。

asr 已有 Parquet 缓存、四进程特征、批量预测和同输入排名核对；不需要重新全栈改写。应先测量“读取／校验／特征／预测／排序”的分段耗时，只优化实际瓶颈，并用同输入数值、Top20及订单差分证明结果一致。面板可在后续以只读方式展示 asr 的候选、阻单和审计记录。

## 4. TSP 的数据、成交与策略不能原样照搬

**免费路线存在，但完整性未实测。** 文档和客户端代码显示，无 Key 的历史日 K 使用 `TickFlow.free()`／`https://free-api.tickflow.org`，文档称当日日线盘后 1—2 小时可用；实时、分钟、盘口能力分档。[配置说明][tsp-config]、[客户端][tsp-client]。因此不能把 TSP 简单归为“必须付费”。

其日线适配器请求 `adjust="none"`，复权因子另取，提供了批量接口；这是比直接混用复权成交价更容易对齐 asr 的设计。[数据适配器][tsp-data]。但本轮没有实际请求该免费 API，**尚未验证可用性、2013 年起覆盖、退市证券、历史 ST、权益明细或来源独立性**。可以列为免费行情交叉核对候选，不能据此宣布现有结算缺口已经解决。也可研究其自定义数据源接口，让面板读取 asr 已有缓存，保持现有主数据流程。[自定义数据源][tsp-custom]。

**成交时钟要区分调用层。** 正式策略配置 `StrategyBacktestConfig` 默认次日开盘 `open_t+1`；底层 `MatcherConfig` 默认 `close_t`。不能拿底层默认值断言整个产品存在当日收盘成交偏差。[策略配置][tsp-strategy]、[撮合配置][tsp-matcher]。

已读撮合实现及测试含整手、一字涨跌停阻单等处理；费用配置仍主要为比例费率，未设印花税时按 0 计算。**不能把默认百万本金、10 持仓及这些费用直接拿来比较 asr。** 本轮也没有核实完整送转、红利补税、换股、退市后回收与期末未平的真实结算。若以后比较引擎，应先做边界情景差分：次日才能卖、跌停延迟退出、最低佣金、整手、除权与现金到账、未知回收保留未平。

**策略名称不能代替定义。** 读取的三个种子中，“超跌反弹”和“放量突破”默认最长持有 15 日，“断板反包”默认 10 日，均不能直接作为 asr 5 日规则的同口径成绩。[超跌种子][tsp-reversal]、[放量种子][tsp-volume]。

尤其是 `broken_board_recovery.py`，描述写着“连板≥2后断板1—2天”，但已读 `compute_signals` 只显式检查当日涨停、量比和涨幅，没有显式实现上述历史连板／断板条件。[种子源码][tsp-broken]。这是接入前必须重新定义与测试的例子，不能仅凭策略名字声称复现了“断板反包”。

若要引入候选，建议先选“超跌修复”“放量突破”两组固定规则，仅抽取入场定义／评分，统一在 asr 执行器下持有 5 日，标注为 **TSP 规则改编基准**。不足 20 只时保留现金并报告暴露，不强行补满股票，也不宣称复现 TSP 原始收益。

## 5. 对 asr 的现实意义与实施顺序

asr 当前约束是 20 万元、100%短线上限、K20、单股5%、收盘形成信号后次日开盘尝试买入，持有5交易日并对未能退出的仓位继续记录。已有原66因子、LightGBM／Ridge、56份历史权重以及2013—2026同步诊断。两项目都不是一个可直接套上相同条件、宣称胜率更高的固定预测模型。

旧扩池 asr 5bp 闭合净胜率 49.68%，只是已闭合批次的诊断值，不是完整资格和真实结算通过后的胜率。上轮已确认6只退市整理证券的旧入场问题；全12账户仍有50个到期未平批次／12只证券，732个持仓相关权益事件中713个待原文核验、22个缺登记日。不能在这些缺口下再用更复杂平台包装出“正式胜率”。详见[最新模型状态](../MODEL_STATUS.md)、[退出与权益证据](asr-exit-action-evidence-2026-11-06.md)。

建议依次进行，前置门槛未通过的研究保留“诊断”标记：

1. **先完成历史资格及结算口径。** 规则按当时已公告信息排除不合格证券；补充现金、股份及到账证据，未知回收继续保留。所有策略使用相同资格，保留旧结果，不能根据亏损名单事后删交易。
2. **补完整流程因果重放和实验台账。** 借鉴 TSP 的截断／扰动检查，借鉴两项目的版本、参数、数据与失败记录；事先登记候选数量、切分、成本和停止条件。已有2013—2026结果被反复观察，这段历史不能再切一块宣称“从未见过的最终盲测”。规则冻结后形成的未来模拟区间才是新的未见验证。
3. **再跑受限的同条件对照。** 原 asr、Ridge及最多两组固定规则改编基准同步测试；沿用20万、100%上限、K20／单股5%、5日、整手、T+1、阻单／延迟退出与一致费用。报告净胜率之外的每笔净期望、平均盈亏、年度稳定性、回撤、换手、未平及现金占用；不以胜率单项决定升级。候选筛选用内层验证，最终评价隔离；多轮查看的外层结果转为开发证据，并保留失败试验。
4. **最后按测量结果加速，并接只读面板。** 保持同输入数值／排序／订单一致，再判断是否值得引入 Polars、矩阵缓存或 TSP 展示层；没有性能证据就不迁移整套系统。QuantDinger 的分布式运行架构暂缓。

本轮交付是固定源码的研究报告和来源指纹，未更改 asr 的因子、权重、数据源或账户结果。59份文件内容核对通过；第三方测试、真实API覆盖、同条件回测和性能基准均未执行，因而没有新的胜率或升级结论。

[qd-license]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/README_CN.md#L750-L761
[tsp-license]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/LICENSE
[qd-factor]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/strategy_v2/factor_research.py#L82-L141
[qd-fold-test]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/tests/test_strategy_evolution.py#L297-L312
[qd-fold]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/strategy_evolution/walk_forward.py#L105-L179
[qd-pbo]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/strategy_evolution/statistics.py#L138-L146
[qd-engine]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/strategy_evolution/engine.py#L206-L227
[qd-data]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/data_sources/cn_stock.py#L72-L91
[qd-members]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/strategy_v2/factor_research.py#L538-L581
[qd-runtime-doc]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/README_CN.md#L473-L505
[qd-rules]: https://github.com/OpenByteInc/QuantDinger/blob/49d6b02be59380e238743d6f52435d7baf092c07/backend_api_python/app/services/instrument_rules.py#L826-L838
[tsp-evidence]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/evidence.py#L154-L286
[tsp-evidence-tests]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/tests/backtest/test_evidence.py#L106-L172
[tsp-evidence-doc]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/docs/backtest-evidence.md
[tsp-stats]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/stats_v2.py#L27-L147
[tsp-mining-config]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/mining.py#L43-L150
[tsp-mining-folds]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/mining.py#L766-L831
[tsp-calendar]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/walkforward.py#L31-L59
[tsp-matrix]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/matrix.py#L426-L480
[tsp-numba]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/numba_runtime.py#L1-L23
[tsp-config]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/docs/configuration.md#L10-L41
[tsp-client]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/tickflow/client.py#L32-L83
[tsp-data]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/data_providers/tickflow_provider.py#L75-L140
[tsp-custom]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/docs/custom-data-source.md
[tsp-strategy]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/strategy.py#L626-L658
[tsp-matcher]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/backtest/engine.py#L110-L163
[tsp-reversal]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/strategy/seeds/oversold_reversal.py#L52-L93
[tsp-volume]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/strategy/seeds/volume_price_surge.py#L42-L81
[tsp-broken]: https://github.com/shy3130/tick-stock-panel/blob/b8303417f18124aa541e39949affee41968ad468/backend/app/strategy/seeds/broken_board_recovery.py#L14-L84
