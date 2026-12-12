# 03 · 独立的因子研究系统

因子研究从可被反驳的假设开始。决策者说明预期机制、信号方向、适用场景、可知时点与失败条件；执行者才把它转成表达式和检查。研究规范见 [因子研究规范](../specs/factor-research.md)。

本系统可以独立启动、筛验、维护因子资产并交付研究结论，无须启动策略研发系统。因子端自行锁定任务与样本，自行完成准入或淘汰；策略端的可选接入不构成因子研究必须经历的下一阶段。

![Factor research workflow and category-specific decisions](assets/factor-research.svg)

[实际操作](factor-workflow.md)从 `python -m engine.factors demo --out runs/factor-study` 开始。研究登记、分数计算和独立复核可以由不同人完成。已有分数可直接交给 CPU 入口，张量模块按需使用。

## 从决策单到分数

| 环节 | 公开内容 | 使用边界 |
| --- | --- | --- |
| 字段处理 | [`validated_score_inputs`](../engine/data/validation.py) | 对已提供字段做正值、价格关系、股本关系等处理；不证明披露时点安全 |
| 表达式 | [`FormulaParser`、`FormulaEngine`](../engine/formula/ops.py) | 解析和计算由调用者提供字段的公式；不自动决定研究方向 |
| 结构度量 | [`formula_tree`、`operator_budget`](../engine/formula/ast_structure.py) | 计算结构、根节点及重叠信息；并非完整的研究配额放行器 |
| 收益标签 | [`fixed_h_valuation`、`execution_exit`](../engine/screen/labels.py) | 分开处理固定持有期估值标签与带执行障碍的退出标签 |
| 候选指标 | [`rank_ic`、`hac`](../engine/screen/labels.py)、[因子指标](../engine/factor_lib/metrics.py) | 统计必须在事先确定的样本及用途下解释 |

运行[公式预检](../engine/factors/signals/structure.py)可核对表达式结构、算子、窗口预算和与同批参考的重叠。参考缺失、相似度较高或出现新算子时，按[因子规范](../specs/factor-research.md)补充必要的因果与经济含义复核。

## 样本边界是研究的一部分

训练、开发、测试段由决策者书面锁定，相邻段按标签期限留隔离带。执行者不能在看过测试结果后改符号、换窗口或重选阈值。标签尚未成熟的样本应保持不可用，并记录原因。

参考适配器支持限定解码日期，但会对整个文件读取字节计算指纹；它不能单独证明训练过程未接触测试信息。批次调用方仍需控制读取字段、成熟标签、预处理拟合范围和中间缓存。

## 评价要匹配用途

选股排序信号、风险提示和拥挤度排雷的目标不同。只看一个平均 IC 可能遗漏条件有效的信号，也可能把偶然有效的信号当成稳定规律。规范区分全天候与事前状态门控的研究路线；门控必须在结果出来前定义。

公开组件提供秩 IC、分组收益、相关性和统计摘要。固定期限标签的分组收益是诊断信息，不能直接当作含真实费用与成交约束的策略净值。如果另一套策略系统选择使用这些因子，它仍须自行进行策略研究、账户撮合和交易审计；这不改变因子端的独立闭环。

## 一个可读的定义实例

[`examples/factor_batch/definition.py`](../examples/factor_batch/definition.py) 保留一个因子的 `SPEC` 与 `compute(panel)`，展示定义、方向、窗口、样本段及计算如何放在同一份源码中。案例参数属于原研究条件，不具迁移意义；仓库不提供其评价结果或准入结论。

[下一篇：因子资产](04-factor-assets.md)
