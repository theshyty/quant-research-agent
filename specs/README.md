# 两套独立系统的研究规范

## 研究一个因子

按[因子研究规范](factor-research.md)定义可知时点、方向、交易日切分、对照和用途。实际操作见[六阶段演练](../docs/factor-workflow.md)，需要自己填的材料和合成预期结果见[因子示例](../examples/factor_research/README.md)。

## 开发一条日线策略

| 需要解决的问题 | 对应文件 |
| --- | --- |
| 怎样从登记走到复核与归档 | [v9.3 主规程](strategy-research.md) |
| 什么情况下可以继续、降级或停止 | [准入决策表](strategy-admission.md) |
| 如何做对照、压力测试和账户归因 | [方法手册](strategy-methods.md) |
| 哪些表要冻结，如何核对底表 | [证据附录](strategy-evidence.md) |
| 在本机生成表格并运行六步 | [工作流](../docs/strategy-workflow.md) · [13 份模板](../examples/strategy_research/) |
| 旧研究使用哪套统计定义 | [v9.2 历史复现](strategy-v92.md) |

新研究使用 v9.3。已有记录保留原始版本、判据和样本接触史。历史账户如需逐字节重现，还要保留原始代码、数据与环境。

## 交付或交换材料

[交付模板](research-delivery.md)分为因子和策略两份，选用本端的部分即可。仅在需要传递预测时才用[可选协议](research-handoff.md)。研究要求、已提供的命令和需要自行提供的真实证据见[实现边界](../docs/09-known-limitations.md)。
