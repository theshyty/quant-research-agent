# 04 · 从因子定义到可选池

可复用的因子资产需要同时记录计算定义、用途、研究条件和证据。公开版保留统计、分类、聚类和取池算法；作者实际使用的因子登记表、关联矩阵、状态和结果不在仓库内。

![Factor evidence and six usage lists](assets/factor-validation.svg)

## 组件入口

| 接口 | 作用 | 调用方需要提供 |
| --- | --- | --- |
| `Examiner` | 因子标签、分组及统计评价 | 同轴行情、基准等输入；使用 CUDA |
| `daily_correlation_matrix` | 共同有效样本上的因子秩相关 | 因子 × 日期 × 证券的秩面板；使用 CUDA |
| `composite_scores` | 对指标行形成综合评分 | 按实现字段结构准备的指标行 |
| `classify_and_cluster` | 用途分类、状态与聚类 | 指标行和对应相关性矩阵 |
| `select_pool` | 根据桶、状态、相关性和数量取池 | 与矩阵顺序一致的行记录 |

[因子指标模块](../engine/factor_lib/metrics.py)和[报表用途筛选](../engine/report/factor_usage.py)共用选取逻辑。按用途过滤状态、覆盖与相关性，默认返回全部符合条件的项目。显式指定 `top_k` 才限制数量。证据不足时允许空池。

## 流程上的约束

先确认因子用途，再解释统计结果。选股、风险控制和拥挤度信号不应强行共用一种准入理由；条件型信号需要明确事前的状态开关。相关性聚类用于发现冗余，不能代替经济解释和独立样本验证。

因子定义、证据、状态、分桶和候选池属于因子系统自己的资产。执行者在因子端回执里保留取池条件、源定义指纹和来源范围；完成资产维护即可在本系统内结案，不要求创建策略。

策略系统选择对接时，可以接收冻结的因子池、定义或预测工件，并按自己的任务检验适用性。因子准入不等于策略准入；接收方可以拒绝采用，未接入也不影响任何一端独立研究。字段、时钟和反馈约定见 [可选对接协议](../specs/research-handoff.md)。

## 本次公开范围

使用[个人因子库](personal-libraries.md)保存公式和可选的统计快照。运行 `factor_library add` 后打开库目录中的 `dashboard.html`。审阅时自行核对标签口径、可知时点、切分和聚类证据。

[因子报表](factor-reports.md)使用原版[因子看板](../engine/report/factor_dashboard.html)和[五表生成逻辑](../engine/report/factor_payload.py)，登记后自动输出 Excel。也可直接把自己的研究结果映射成目录、月表、期限表、矩阵与聚类，无需另建库。

[返回因子研究](03-factor-research.md) · [另一套独立系统：策略研发](05-strategy-layers.md) · [可选对接协议](../specs/research-handoff.md)
