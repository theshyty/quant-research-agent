# 示例入口

[研究对照示例](research_extensions.py)按[说明](../docs/research-controls.md)分别执行 clocks、variants 和可选 models。

| 需要什么 | 从这里取 | 使用办法 |
| --- | --- | --- |
| 因子研究的输入与预期结果 | [空模板与合成样例](factor_research/README.md) | 按[因子演练](../docs/factor-workflow.md)重算，查看拒绝与待核验的情况 |
| 策略研究的 13 份文件 | [研究卡、账户结构与 CSV 空表头](strategy_research/) | 按[策略演练](../docs/strategy-workflow.md)创建自己的副本，分步填表 |

对真实研究使用 `init` 形成独立副本，保证示例文件可重复使用。将自己的数据与审批保存在仓库以外或已忽略的本机目录。

只想存一条自己的记录时，复制 [factor_record.json](factor_record.json) 或 [strategy_record.json](strategy_record.json)，按[登记说明](../docs/personal-libraries.md)替换字段。示例只含文字定义。

想在普通 CPU 上从合成行情开始时，选择[因子回放](../docs/factor-replay.md)或[策略回放](../docs/strategy-replay.md)。每组会生成自己的可替换输入、决策单和回执。

## 两组关键工序案例

两个案例分别来自因子研究系统和策略研发系统，彼此独立。它们保留原源码中的公式、方向、日期和参数，说明各自系统中的一个工序。固定参数不具迁移意义，不构成对使用者数据的推荐。

| 案例 | 文件 | 展示到哪一步 |
| --- | --- | --- |
| [因子定义](factor_batch/README.md) | `SPEC` 与 `compute(panel)` | 定义元数据和截面分数计算 |
| [季度训练](strategy_batch/README.md) | 截面预处理、季度 Ridge、原日期常量 | 训练、预测及训练审计 |

因子案例不调用策略案例，策略案例也不要求先运行因子案例。两者没有附带完整批次的私有取池、前序缓存、报表或绩效。使用者在所选系统内部组装自己的研究任务；确有对接需求时，再按 [协议](../specs/research-handoff.md) 交换工件。
