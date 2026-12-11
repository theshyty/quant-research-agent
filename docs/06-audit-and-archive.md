# 06 · 策略系统的交易审计与归档

交易审计回答“这份结果是否遵守了既定计算和执行口径”，研究决策回答“这个证据是否足以继续”。两者都需要证据，不能互相替代。

本页描述策略系统内部的账户、试验与策略参数档案。因子系统有自己的 [因子资产与研究结案](04-factor-assets.md)，不以完成这里的策略账户流程作为运行前提。两端可复用指纹或归档工具，但各自保存任务、证据和结论。

## 账户与账本

| 检查 | 实现入口 | 说明 |
| --- | --- | --- |
| 买入资格、双时点 ST 核对 | [guards.py](../engine/account/guards.py) | 买入池处理与订单后置断言分别提供 |
| 连续持仓、现金和费用 | [simulator.py](../engine/account/simulator.py) | 依赖真实状态与价格字段；持仓突转 ST 有优先处理 |
| 未报价资产双界 | [guards.py](../engine/account/guards.py) | 同时保留末次可信价和归零口径，披露占比 |
| 重构持仓及现金核对 | [ledger.py](../engine/account/ledger.py) | `reconstruct_positions` 对每日账本、订单和公司行动进行核对 |
| 个股极值、退市审计 | [ledger.py](../engine/account/ledger.py) | `stock_pnl_extremes`、`delisted_audit` 接受使用者自己的账本与行情 |
| 账户规模与集中度对照 | [concentration.py](../engine/account/concentration.py) | 需要同窗、同配置对照的输入证据 |
| 晋升证据结构 | [evidence.py](../engine/strategy_lib/evidence.py) | 提取的字段及窗口检查函数，不等于完整的注册器 |

“交易规则有实现”不等于所有市场、板块和数据版本均已被验证。使用者应核对当时适用的交易制度、状态源和金额单位；本仓库保留原代码假设，没有连接实时规则服务。

## 试验与稳健性档案

[`compute_pbo_cscv`](../engine/overfit/diagnostics.py) 接受日期 × 变体的日收益矩阵。输入应包括同批次实际试过的全部变体，否则诊断会遗漏选择过程。DSR、极值月剔除、执行延迟与参数邻域检查分别回答不同问题，不能把其中一个数值当成收益保证。

上述诊断不替代独立样本、可知时点或全部多重检验控制，也不自动签发因子或策略准入。

## 参数包

[`models.py`](../engine/archive/models.py) 支持线性模型、树模型、张量权重和规则配置的折次保存。清单登记特征顺序、训练与预测日期、预处理说明、文件大小和 SHA-256。`verify_model_bundle` 核对清单、日期因果关系和文件完整性，拒绝不合格的路径与包内容。

保存的参数与预处理必须能对应到实际使用的训练折。哈希相符只能证明文件未发生未登记变化，不能证明训练数据没有泄漏或经济假设正确。仓库提供这些函数，不提供作者的参数包。

## 交接与清理

策略端执行回执记录本系统实际执行项和失败；策略主结论引用客观证据，遵循 [交付规范](../specs/research-delivery.md) 的策略模板。可选独立审核者根据 [签发模板](../agents/handoff_templates/review-signoff.md) 给出范围明确的意见。该签发不替代因子端自身的验收。

仅公开 Windows [回收站组件](../engine/archive/recycle.py)。调用者必须先核对目标归属与绝对路径；回收不可用时应保留文件，不改为永久删除。本仓库没有附带批次清理调度入口。

[下一篇：自备数据](07-bring-your-own-data.md)
