# 因子定义工序

[`definition.py`](definition.py) 展示一个完整的 `SPEC` 元数据对象及 `compute(panel)`。原始定义表达短期换手相对常态与收盘承压的组合，计算返回日期 × 证券的分数。

| 位置 | 说明 |
| --- | --- |
| `SPEC` | 原公式、方向、窗口、用途标签及切分日期 |
| `_positive` | 将不满足有限正值条件的数据视为缺失 |
| `compute(panel)` | 价格承压、换手比、有效证券掩码和截面排名 |

输入 `panel` 是字段到 DataFrame 的字典。字段为 `traded`、`action_blocked`、`eligible`、`close`、`high`、`total_turnover`、`volume`、`turnover_rate`、`limit_up`、`limit_down`，所有字段须同轴；这里的涨跌停字段必须是价格，不是布尔掩码。未复权价格、成交额和成交量的单位需使 `total_turnover / volume` 与价格一致。

原窗口、方向与样本段原样保留。`compute` 返回原始分数，`SPEC.direction` 的后续使用由评价或策略调用方负责，不能未读定义就直接把高分当作买入信号。定义中的标识、用途和历史切分不是本仓库提供的绩效或准入证明。

本例覆盖因子系统内部的“定义 → 分数”。该系统内的候选统计、独立样本验证和因子资产登记需由调用者组装；不要求继续进行取仓或账户撮合。另一套策略系统可以选择接收因子工件，也可以完全独立研究。仓库没有作者的输入或研究结果。

[返回案例目录](../README.md) · [数据契约](../../docs/07-bring-your-own-data.md)
