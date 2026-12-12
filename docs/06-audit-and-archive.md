# 06 · 为什么一条入围策略会停在观察

合成演练中，开发期只有一条唯一候选路径。90 个交易日可形成 924 次互补留出，排名 PBO 仍然为空。到了连续 Test，单只持仓剔除后没有可核对的组合。示例明确把 F1 标为阻断，状态为 `watch`。即使统计证据达到 E3，仍需逐项复核。

![Strategy checks and separate review outcomes](assets/strategy-admission.svg)

## 账户与账本

公开模拟器已修复此前发现的开盘信息时点、首日损益、状态缺失与当日可卖量等问题；使用者仍需提供与实际时点一致的价格、状态和成交字段。其他覆盖边界见 [已知限制](09-known-limitations.md)。

| 检查 | 实现入口 | 说明 |
| --- | --- | --- |
| 买入资格、双时点 ST 核对 | [guards.py](../engine/account/guards.py) | 买入池处理与订单后置断言分别提供 |
| 连续持仓、现金和费用 | [simulator.py](../engine/account/simulator.py) | 依赖真实状态与价格字段；持仓突转 ST 有优先处理 |
| 未报价资产双界 | [guards.py](../engine/account/guards.py) | 同时保留末次可信价和归零口径，披露占比 |
| 重构持仓及现金核对 | [ledger.py](../engine/account/ledger.py) | `reconstruct_positions` 对每日账本、订单和公司行动进行核对 |
| 个股极值、退市审计 | [ledger.py](../engine/account/ledger.py) | `stock_pnl_extremes`、`delisted_audit` 接受使用者自己的账本与行情 |
| 账户规模与集中度对照 | [concentration.py](../engine/account/concentration.py) | 需要同窗、同配置对照的输入证据 |
| 旧证据结构 | [evidence.py](../engine/strategy_lib/evidence.py) | 旧字段及窗口检查。新批次使用 [v9.3 复核](../engine/strategies/admission/strategy_admission.py) |

“交易规则有实现”不等于所有市场、板块和数据版本均已被验证。使用者应核对当时适用的交易制度、状态源和金额单位；本仓库保留原代码假设，没有连接实时规则服务。

已核对公开 `ledger.py`：它提供 `reconstruct_positions(daily, orders, panel, initial_cash, *, holdings=None)`，接收已经加载的账本和行情，按内置容差核对成交金额、净现金流、公司行动、双界估值及可选原持仓；返回持仓周期和检查记录。`stock_pnl_extremes` 与 `delisted_audit` 在这些输入之上汇总极值、退市及突转 ST 信息。**该文件没有命令行解析器，不能照搬未公开的账本审计 CLI。**

## 按证据找问题

1. **定位试验。** 对齐交易日、收益、基准、参数和代码指纹。保留候选、基线、诊断和全部失败试验。账户证据按窗口和资金档核对。
2. **检查开发选择。** 只有候选参与排名。相同的费后路径只排一次。开发期按相对基准的风险调整表现选优，在留出段分别记录同一赢家的超额非正和绝对收益非正。前者达到 30% 触发 F2。
3. **检查独立证据。** 固定并验证封存摘要，按登记窗口核对预测、配对对照和 E0–E3。开发样本不能混入独立证据。查清样本暴露次数及 DSR 的试验数。
4. **逐条解释红旗。** 分开记录 F1 极值敏感、F2 相对失效和 F3 历史反转。缺少必要检验时保留缺口。不能把未运行的步骤标为通过。
5. **拆开报告结论。** 研究资格、正式登记、独立计数与资金适用性需要各自的依据。前向材料遵循事前计划分期追加，已揭晓的样本保留历史版本。

实际命令与常见错误见[复核操作](strategy-workflow.md)。精确定义见[决策表](../specs/strategy-admission.md)、[方法手册](../specs/strategy-methods.md)与[证据附录](../specs/strategy-evidence.md)。

## 参数包

[`models.py`](../engine/archive/models.py) 支持线性模型、树模型、张量权重和规则配置的折次保存。清单登记特征顺序、训练与预测日期、预处理说明、文件大小和 SHA-256。`verify_model_bundle` 核对清单、日期因果关系和文件完整性，拒绝不合格的路径与包内容。

保存的参数与预处理必须能对应到实际使用的训练折。哈希相符只能证明文件未发生未登记变化，不能证明训练数据没有泄漏或经济假设正确。仓库提供这些函数，不提供作者的参数包。

## 交接与清理

策略端执行回执记录本系统实际执行项和失败；策略主结论引用客观证据，遵循 [交付规范](../specs/research-delivery.md) 的策略模板。独立审核者根据 [签发模板](../agents/handoff_templates/review-signoff.md) 给出范围明确的意见。该签发不替代因子端自身的验收。

仅公开 Windows [回收站组件](../engine/archive/recycle.py)。调用者必须先核对目标归属与绝对路径；回收不可用时应保留文件，不改为永久删除。本仓库没有附带批次清理调度入口。

[下一篇：自备数据](07-bring-your-own-data.md)
