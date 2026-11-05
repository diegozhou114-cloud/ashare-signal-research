# asr 的 GitHub 模型与数据工具核查

核查日：2026-11-05。固定源码提交，核对 README、许可及部分实现；没有执行第三方安装脚本，也没有验证其宣传收益。完整元数据、提交和证据 SHA 见 [来源记录](../research/github-quant-audit-2026-11-05.json)。这是一轮针对性筛选，不是全 GitHub 排名。

## 热度和适用性

Star 时间列表接口均返回 404；GraphQL 对正 Star 仓库返回空列表，不能解释为近期零增长。另行保存的 [GitHub Python 周榜](https://github.com/trending/python?since=weekly)页面显示 **TradingAgents 本周 2,986 Star**；该数字是榜单当次显示，未独立核算净增、退星或刷星，也不代表预测能力。其余项目未核实近期增速，总 Star 只作检索线索。[周榜摘录](../research/github-trending-python-weekly-2026-11-05.json)。

| 项目 | 当次总 Star | 创建时间 | 对 asr 的用途与判断 |
|---|---:|---|---|
| [Qlib](https://github.com/microsoft/qlib) | 49,997 | 2020-08 | 成熟量化框架；本轮移植 MIT Alpha158 公式，同数据、目标和成交条件比较，适合数值对照 |
| [RD-Agent](https://github.com/microsoft/RD-Agent) | 15,232 | 2024-04 | AI 因子研究流程；借鉴实验追踪，不启用无限自我搜索 |
| [Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) | 37,661 | 2026-04 | 较新的 AI 量化平台，README 声称有因子库和回测；A 股 T+1、涨跌停、历史资格未核实，尚不能直接比较胜率 |
| [TradingAgents](https://github.com/TauricResearch/TradingAgents) | 120,648 | 2024-12 | LLM 多角色投研，Apache-2.0；周榜有增星显示，但依赖文本和工具，缺少本项目可复放的历史时点输入 |
| [TradingAgents-CN](https://github.com/hsliuping/TradingAgents-CN) | 32,800 | 2025-06 | 中文投研应用；许可为 Apache 核心加专有应用层的混合许可，不能把整个项目当 Apache 开源模型 |
| [QuantaAlpha](https://github.com/QuantaAlpha/QuantaAlpha) | 1,649 | 2026-01 | 因子自动演化线索；README 有 MIT 标识，固定源码树未找到许可文件；未引入其代码或引用其收益作对照 |
| [QuantMind](https://github.com/qusong0627/QuantMind) | 1,865 | 2026-04 | AGPL-3.0，整合多种研究工具；集成功能不等于独立模型的增量预测能力 |
| [CNEquity](https://github.com/rootSunc/CNEquity) | 948 | 2026-06 | Apache-2.0，免费 A 股数据治理线索；最值得继续审计历史 ST、退市、PIT 与来源证据 |
| [a-stock-data](https://github.com/simonlin1212/a-stock-data) | 11,500 | 2026-05 | Apache-2.0，A 股数据服务；读取范围、历史可得时间和完整性需用实际响应核查 |

“较新”和“近期涨星已核实”是不同结论。Vibe-Trading 等项目较新且已有热度，但本次没有其可核实的近期 Star 时间序列，不能称为已验证的增速领跑者。不能从上表判断 asr 落后或领先于整个开源市场。

## 本轮实际接入的外部基准

Qlib 固定提交：`54355232463878d2eebb91fe0ee5fa7fa1f5976c`。保留 Alpha158 的 9 个 K 线、4 个相对价格和 29×5 个滚动特征，使用本地 pandas 实现；用验证过的实际成交额计算 VWAP。

输入采用 asr 后复权价和原始成交股数，训练采用 asr 的次日开盘起算 5 日排名标签、原 100 棵树 LightGBM 或原 Ridge 参数，账户采用 20 万元、K20、100% 上限和原成交约束。因此名称明确为 **Qlib Alpha158 adapted**。这控制了特征比较条件，但没有复现 Qlib 默认数据处理、收益标签、TopkDropout、收盘成交或官方回测收益；不把改编基准的结果归因于完整 Qlib 框架。

其他 AI 投研项目需要先固定历史数据、当时公告/新闻、提示词、模型版本、调用费用和成交时钟，才能进入公平数值比较。把今天的大模型解释塞回过去的行情，会引入未来知识。

## CNEquity 源码提供的具体线索

固定提交：`7b12dd1ddde9e587f64f2ef9f5b3ccd2e15fc21b`。源码与 Apache 许可的参考存档为 [压缩包](../research/vendor/cnequity_reference.tar.gz)，只用于审计，没有作为本轮运行依赖。

- `adapters/baostock/st_history.py` 请求 `date,code,tradestatus,isST`，逐日输出正常、风险及停牌证据，缺行保持未知；文档说明历史 ST 从 2016 年起。它是补齐数据的候选入口，仍缺 asr 2013—2015 年范围及实际逐股覆盖审计。
- `derive/trading_status_history.py` 从股票内部无成交 K 线的日期推导停牌；行情供应缺失也可能产生空洞，不能直接当作交易所确认停牌。
- `domain/pit.py` 的严格模式检查观察时间不晚于研究时点，排除回填/重建来源；有披露日期不等于已证明当时存在相同版本的数据。
- `domain/trading_status.py` 区分同日一手状态、当前快照倒填和派生状态；`quality/trading_status_coverage.py` 把成交状态覆盖与历史 ST 证据分开统计。这些边界值得借鉴。

本轮没有因此把未知历史状态改成正常，也没有把第三方覆盖声明算成 asr 已通过资格。后续应先抽样核对正常与 ST 日期、变码、失败/空响应，再决定是否全量接入。

## REA

已核对 [morluto/rea](https://github.com/morluto/rea) 的官方 README 和固定提交 `71f680d7c1aa7a45ba0325fe87b104744b0c105f`。它是逆向分析工具；本轮候选已有可读源码，未遇到必须反编译的二进制模型，因此没有安装或调用 REA。反编译本身也不能提供模型训练数据、历史时点输入或有效性证明。
