# 工程组件导航

[扩展模块](../docs/research-controls.md) · [数据时钟](data/fundamentals.py) · [周期](factors/signals/periods.py) · [快筛路线](factors/screening/routes.py) · [保护目标](strategies/admission/objectives.py) · [模型](strategies/development/sequence_models.py) · [离场与仓位](strategies/execution/variants.py) · [待审](review_queue.py)

这里同仓收录两套独立系统使用的工程组件。模块分类用于源码导航，不构成“先因子、后策略”的统一调度。每套系统接受自己的输入和配置，维护自己的任务与产物，不连接作者数据库。

要直接用自己的文件运行，请先选择[因子分数计算](../docs/README.md#factor)、[策略收益诊断](../docs/README.md#strategy)、[行情和规则接入](../docs/README.md#market)或[参数包检查](../docs/README.md#model)。下面的表按实现位置列出源码。

| 直接运行 | 在自己的 Python 工程中复用 |
| --- | --- |
| [engine.factors](factors/__main__.py) | [六步操作](../docs/factor-workflow.md) · [流程编排](factors/workflow.py) · [样本登记与前向状态](factors/validation/registry.py) |
| [engine.strategies](strategies/__main__.py) | [六步操作](../docs/strategy-workflow.md) · [流程编排](strategies/workflow.py) · [封存证据](strategies/registration/freeze.py) |
| [engine.factor_replay](factor_replay.py) | `demo`、`run_task` 计算预设候选，输出可登记记录与回执 |
| [engine.strategy_replay](strategy_replay.py) | `execute` 单独运行多臂账户，按需读取冻结预测 |
| [engine.factor_library](factor_library.py)、[engine.strategy_library](strategy_library.py) | 两端复用[个人登记逻辑](personal_library.py)，各自调用原版模板和表格代码，支持整库登记和直接生成 |
| [engine.factor_eval](factor_eval.py) | `read_input`、`evaluate_factor`、`write_result`，可拆开调用 |
| [engine.strategy_eval](strategy_eval.py) | `diagnose` 核算试验，`assess` 可选核对证据。底层[统计函数](strategy_lib/statistics.py)可分别调用 |
| [engine.handoff](handoff.py) | `pack` 生成冻结包，`verify` 返回报告，`read` 先校验再返回信号表 |

## 生成报表

| 数据源 | 代码 | 本地输出 |
| --- | --- | --- |
| [因子档案、月度与期限表、相关矩阵和聚类](../docs/factor-reports.md) | [因子看板与数据](report/factor_report.py)、[五张表](report/factor_payload.py)、[用途](report/factor_usage.py)、[Excel](report/factor_excel.py) | HTML、XLSX |
| [策略登记、归档曲线、窗口与可选证据](../docs/strategy-reports.md) | [策略看板与数据](report/strategy_report.py)、[汇总表](report/strategy_tables.py) | HTML、CSV、Markdown |

两个模块都提供 `load_source`、`render` 和 `demo_source`。要把报表接到已有系统，可复用示例输入映射，避免改动模板和生成器。

## 因子研究系统

| 阅读入口 | 提供的能力 |
| --- | --- |
| [公式结构](factors/signals/structure.py)、[分数检查](factors/screening/scores.py)、[抽检](factors/screening/audit.py) | 登记后的结构与预算、开发评分、分层抽查 |
| [精验准备](factors/validation/prepare.py)、[配对诊断](factors/evaluation/diagnostics.py)、[分类判据](factors/evaluation/admission.py) | 基线与规则、可比证据、按类别检查 |
| [用途筛选](report/factor_usage.py) | 指标和报表共用各用途的入选规则 |
| [字段处理](data/validation.py) | 因子输入的合法值处理 |
| [公式算子](formula/ops.py)、[结构度量](formula/ast_structure.py) | 表达式解析、张量计算及 AST 基础度量 |
| [标签与统计](screen/labels.py) | 固定期和执行退出标签、IC、HAC、分组收益 |
| [因子指标](factor_lib/metrics.py) | GPU 评价、相关性、用途分类、聚类和取池 |
| [因子载荷](report/factor_payload.py)、[因子模板](report/factor_dashboard.html) | 因子系统自己的指标报告 |

因子端可以在完成研究结论和因子资产维护后结案，无须进入策略账户流程。入口见 [因子系统说明](../docs/03-factor-research.md)。

## 策略研发系统

| 阅读入口 | 提供的能力 |
| --- | --- |
| [登记](strategies/registration/records.py)、[抽检](strategies/development/screening.py)、[独立性](strategies/selection/independence.py) | 试验角色、抽样与配对、开发候选的冲突检查 |
| [统计](strategy_lib/statistics.py)、[复核](strategies/admission/strategy_admission.py) | 开发期超额选优、去重、样本外证据和阻断项 |
| [分析](strategy_lib/analytics.py)、[曲线](strategy_lib/curves.py)、[证据](strategy_lib/evidence.py) | 策略区间/相关性分析、曲线结构及准入字段检查 |
| [撮合](account/simulator.py)、[资格](account/guards.py)、[账本](account/ledger.py)、[集中度](account/concentration.py) | 连续账户、ST 防线、现金与退市核对、小账户对照 |
| [过拟合诊断](overfit/diagnostics.py) | PBO/CSCV、DSR、极值月、延迟和参数邻域 |
| [模型包](archive/models.py)、[策略模板](report/strategy_dashboard.html) | 策略训练折归档及完整策略看板模板 |

策略端从自己的假设和自备信号/规则开工，调用方提供目标权重、面板或特征，不要求先运行因子端。入口见 [策略系统说明](../docs/05-strategy-layers.md)。

## 可复用工具与可选对接

[参考适配器](data/adapters/local_example.py)、[路径配置](data/paths.py) 和 [Windows 回收工具](archive/recycle.py) 是可按需使用的基础组件。复用函数或数据格式不意味着共用研究任务、数据库或验收状态。

双方选择协作时，按 [对接协议](../specs/research-handoff.md) 交换冻结工件与反馈。协议不是强制调用链，也不自动启动另一系统。

[个人库](../docs/personal-libraries.md)可以单独使用。完整生产准入、数据构建和批次调度仍由使用者管理。`strategy_lib` 不等同于统一四层策略插件框架；`screen` 也不包含完整快筛流程。实现状态与依赖见 [系统总览](../docs/01-pipeline-overview.md) 和 [环境](../docs/08-environment.md)。
