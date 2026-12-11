# 工程组件导航

这里同仓收录两套独立系统使用的工程组件。模块分类用于源码导航，不构成“先因子、后策略”的统一调度。每套系统接受自己的输入和配置，维护自己的任务与产物，不连接作者数据库。

## 因子研究系统

| 阅读入口 | 提供的能力 |
| --- | --- |
| [字段处理](data/validation.py) | 因子输入的合法值处理 |
| [公式算子](formula/ops.py)、[结构度量](formula/ast_structure.py) | 表达式解析、张量计算及 AST 基础度量 |
| [标签与统计](screen/labels.py) | 固定期和执行退出标签、IC、HAC、分组收益 |
| [因子指标](factor_lib/metrics.py) | GPU 评价、相关性、用途分类、聚类和取池 |
| [因子载荷](report/factor_payload.py)、[因子模板](report/factor_dashboard.html) | 因子系统自己的指标报告 |

因子端可以在完成研究结论和因子资产维护后结案，无须进入策略账户流程。入口见 [因子系统说明](../docs/03-factor-research.md)。

## 策略研发系统

| 阅读入口 | 提供的能力 |
| --- | --- |
| [分析](strategy_lib/analytics.py)、[曲线](strategy_lib/curves.py)、[证据](strategy_lib/evidence.py) | 策略区间/相关性分析、曲线结构及准入字段检查 |
| [撮合](account/simulator.py)、[资格](account/guards.py)、[账本](account/ledger.py)、[集中度](account/concentration.py) | 连续账户、ST 防线、现金与退市核对、小账户对照 |
| [过拟合诊断](overfit/diagnostics.py) | PBO/CSCV、DSR、极值月、延迟和参数邻域 |
| [模型包](archive/models.py)、[策略模板](report/strategy_dashboard.html) | 策略训练折归档及自己的空白报告模板 |

策略端从自己的假设和自备信号/规则开工，调用方提供目标权重、面板或特征，不要求先运行因子端。入口见 [策略系统说明](../docs/05-strategy-layers.md)。

## 可复用工具与可选对接

[参考适配器](data/adapters/local_example.py)、[路径配置](data/paths.py) 和 [Windows 回收工具](archive/recycle.py) 是可按需使用的基础组件。复用函数或数据格式不意味着共用研究任务、数据库或验收状态。

双方选择协作时，按 [对接协议](../specs/research-handoff.md) 交换冻结工件与反馈。协议不是强制调用链，也不自动启动另一系统。

两套系统各自的完整本地库登记 CLI、数据构建和批次调度没有发布。`strategy_lib` 不等同于统一四层策略插件框架；`screen` 也不包含完整快筛流程。实现状态与依赖见 [系统总览](../docs/01-pipeline-overview.md) 和 [环境](../docs/08-environment.md)。
