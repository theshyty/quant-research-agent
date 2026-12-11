# 工程组件导航

组件按研究工序组织。它们接受调用者提供的数据和配置，不连接作者的数据库。

| 目录 | 阅读入口 | 提供的能力 |
| --- | --- | --- |
| `data` | [参考适配器](data/adapters/local_example.py)、[字段处理](data/validation.py) | 冻结视图、数组列面板及合法值处理 |
| `formula` | [算子](formula/ops.py)、[结构度量](formula/ast_structure.py) | 表达式解析、张量计算及 AST 基础度量 |
| `screen` | [标签与统计](screen/labels.py) | 固定期和执行退出标签、IC、HAC、分组收益 |
| `factor_lib` | [因子指标](factor_lib/metrics.py) | GPU 评价、相关性、用途分类、聚类和取池 |
| `strategy_lib` | [分析](strategy_lib/analytics.py)、[曲线](strategy_lib/curves.py)、[证据](strategy_lib/evidence.py) | 区间/相关性分析、曲线结构及准入字段检查 |
| `account` | [撮合](account/simulator.py)、[资格](account/guards.py)、[账本](account/ledger.py)、[集中度](account/concentration.py) | 连续账户、ST 防线、现金与退市核对、小账户对照 |
| `overfit` | [诊断](overfit/diagnostics.py) | PBO/CSCV、DSR、极值月、延迟和参数邻域 |
| `archive` | [模型包](archive/models.py)、[回收站](archive/recycle.py) | 训练折参数及指纹清单；Windows 回收支持 |
| `report` | [载荷](report/factor_payload.py)、[因子模板](report/factor_dashboard.html)、[策略模板](report/strategy_dashboard.html) | 使用者结果的载荷组织和空白渲染模板 |

完整本地库登记 CLI、数据构建和批次调度没有发布。`strategy_lib` 不等同于统一四层策略插件框架；`screen` 也不包含完整快筛流程。实现状态与依赖见 [流程总览](../docs/01-pipeline-overview.md) 和 [环境](../docs/08-environment.md)。
