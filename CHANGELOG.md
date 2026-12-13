# 版本记录

## 2026-12-13 · Research controls

- Separate lookback, forecast horizon, rebalance interval and actual holding time. Add financial data clocks, active peer comparisons, three CPU screening routes and itemized review.
- Register a return, defense or portfolio objective. Compare exits, risk and sizing with the same account simulator. Preserve every model prediction and a fixed blend.
- Keep original evidence grades and outstanding issues when preparing a human review. Refresh the six English diagrams, examples and [implementation guide](docs/research-controls.md).

Synthetic regression checks only. No independent model review or market performance claim.

## 2026-12-12 · 两条独立研究流程与策略 v9.3

- 新增 [因子工作流](docs/factor-workflow.md)和[策略工作流](docs/strategy-workflow.md)。各有 `init`、`demo` 和可单独使用的研究步骤。两端分别登记和复核，信号交接保持可选。
- 因子端统一分用途筛选，默认不设数量上限。新增切分、结构、快筛抽检、配对诊断、分类证据及前向登记。策略端增加纸面抽检、账户配对、独立性预检、封存和分期复核。
- 新版使用同窗基准、完整日历、开发路径去重、同一赢家的相对与绝对留出结果。单一候选仍做留出检查。保留 v9.2 历史统计及旧库恢复。
- 修正基准前缀、指定时钟缺价、历史容量、限价和强制退出受阻的处理。旧账户重放如需相同历史撮合结果，请使用当时的代码和数据。
- 更新双语首页、[六张全英文流程图](docs/01-pipeline-overview.md)、离线导航、操作说明及[规范](specs/README.md)。

## 2026-12-12 · 复用原版报表生成器

- 因子库和策略库分别接入原版页面、交互和报表组装逻辑，停用单独的简版页面。旧登记和快照仍可读取。
- [因子库](docs/factor-reports.md)入库后生成五页 Excel 和看板。[策略库](docs/strategy-reports.md)同步生成看板和 CSV、Markdown 总表。
- 新增 `demo-source` 生成完整合成输入，`render` 直接读取自有结果生成报表。已有 [`add`](docs/personal-libraries.md) 也能登记带版本的全库结果。旧库可以执行 `export-dashboard` 刷新全部报表。

## 2026-12-12 · 个人库与单轮离线回放

- 新增独立的[因子任务](docs/factor-replay.md)和[策略任务](docs/strategy-replay.md)。按预设输入执行一轮，保留输入指纹、失败说明和可登记的记录，策略端按需接收冻结预测。
- [个人因子库和策略库](docs/personal-libraries.md)支持 JSON、CSV、版本冲突检查、离线查看和快照恢复。沿用原有报表模板的样式，保留资料缺项。登记与正式准入分别处理。
- 补充[下载与依赖](docs/08-environment.md)、示例记录和合成测试。原有因子评估、策略诊断和信号交接命令继续可用。

## 2026-12-12 · 可以独立运行的因子、策略和交接工具

- [首次使用](docs/README.md)提供三个 CPU 示例、输入样本、换文件命令和结果核对方法。不需要数据库或模型服务。
- [因子评估](engine/factor_eval.py)读取长表，按信号日统计 IC、可评数量、分组和 HAC。保留缺失标签。
- [策略诊断](engine/strategy_eval.py)使用登记角色，基线与诊断臂只留账。可追加样本外证据、同窗对照、硬性检查、证据等级、红旗及部署标签。程序不执行登记或晋升。
- [可选交接](engine/handoff.py)支持预测打包、指纹和时间核查、只读接收与筛选。两套系统仍可独立使用。
- 修复公开版开盘撮合引用当日收盘信息、收盘卖款提前可用、成交上限为零、首日损益、买入状态缺证、当日可卖数量和归档曲线漏检等问题。新增成交时钟字段，基准需要覆盖首次执行前一交易日。
- 修复旧诊断 CLI 超额夏普缺少基准、CSCV 和 DSR 使用日期不一致、样本外亏损统计及 Calmar 初始回撤等问题。输入缺失和基准未覆盖日期的处理见[使用指南](docs/README.md#strategy)。

## 2026-12-12 · 日线策略规范 v9.2

- 发布[日线策略引擎 v9.2](specs/strategy-research.md) 的公开适配版，保留七章与两份附录。登记卡在试验前锁定主判据、试验角色和 Test 使用预算。对照有采纳、拒绝和不确定三种结果。
- 新增[策略研发图](docs/assets/strategy-research.svg)与[证据分级图](docs/assets/strategy-admission.svg)，分别展示四层策略、账户对照与归因，以及完整性、证据、红旗、部署标签与前向复核。
- 更新[双系统总览](docs/assets/pipeline.svg)和[因子研究图](docs/assets/factor-research.svg)。四张流程图均采用英文。因子规范沿用 v9，两套系统仍可各自完成研究。
- 同步角色说明、决策单、执行回执及交付要求。附录 B 的模拟数值沿用原文，未独立复现。此次版本号仅指策略规范，公开代码现状见[已知限制](docs/09-known-limitations.md)。

## 2026-12-11 · 系统边界说明修正（main）

- 纠正首次公开文档把因子研究和策略研发串成同一条流水线的表达。两者是完全独立的系统，各自开工、决策、执行、验收和归档。
- 首页图及中英文简介改为两个并列闭环；跨系统仅通过可选工件交接与反馈协议连接。
- 角色模板、任务单、回执、导航和案例说明补充所属系统，明确策略端可使用自备信号或规则，因子端可独立完成因子资产维护。
- 本次只修正文档与图示，Python 源码及参数未变。`v9.0.0` 保留为首次发布的历史快照，最新架构说明以 main 为准。

## v9.0.0 — 2026-12-11

首次公开发布：从作者迭代中的研究系统提取可复用工程组件，按工序重排路径，公开架构、角色契约、研究规范和两个关键工序案例。

- 发布公式计算、标签与因子统计、账户撮合、账本审计、过拟合诊断和模型归档组件。
- 提供决策单、执行回执、审核签发单三个空白模板；独立审核者仍属于待接入设计。
- 案例保留原有公式、参数和切分日期；源码重排仅进行导入与路径的机械适配。
- 数据、实库登记、研究结果、预测和训练参数包不随版本发布。
- 验证：24 个所选 Python 文件的逻辑 AST 对照一致，编译及 21 个模块导入检查通过，已有测试 25 项通过。Windows 动态库加载条件及未覆盖范围见 [环境说明](docs/08-environment.md)。

演进脉络：早期研究脚本逐步整理为按角色分工、用文件交接、以工程检查约束研究执行的工作流；本次是公开组件整理，不新增研究结论。
