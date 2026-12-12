# Quant Research Agent

这里展示两套独立的 A 股研究系统。**自动因子挖掘**检验信号是否有效，**日线策略研发**从自备信号或交易规则出发，检验扣除交易成本后策略能否成立。

[English](README.en.md) · [因子研究 v9](specs/factor-research.md) · **[日线策略引擎 v9.2](specs/strategy-research.md)** · [自备数据](docs/07-bring-your-own-data.md)

![Two independent research systems with optional exchange of frozen signals and attribution](docs/assets/pipeline.svg)

**查看英文模块图**　[因子挖掘与入库](docs/assets/factor-research.svg)　·　[策略研发与归因](docs/assets/strategy-research.svg)　·　[证据分级与准入](docs/assets/strategy-admission.svg)

<details>
<summary>English diagram source (Mermaid)</summary>

```mermaid
flowchart TB
  subgraph FR["Factor research · v9"]
    direction TB
    F0["Decision maker · hypothesis, direction, horizon and splits"]
    F1["Executor · point-in-time inputs, labels and syntax budget"]
    F2["Train + Dev · residual rank IC, overlap and long-only lift"]
    F3{"Approve blind validation?"}
    F4["Test · decay, stability, regimes and counterexamples"]
    F5{"Meets the criteria for its use?"}
    F6["Factor record · definition, cluster, lineage and limits"]
    F7["Factor report and execution receipt"]
    F8["Optional independent review · proposed"]
    F0 --> F1 --> F2 --> F3
    F1 -->|Invalid inputs| F0
    F3 -->|Revise or stop| F0
    F3 -->|Yes| F4 --> F5
    F5 -->|Yes| F6 --> F7
    F5 -->|No - record failure| F7
    F7 -->|New study| F0
    F7 -.-> F8
  end
  subgraph SR["Daily strategy research · v9.2"]
    direction TB
    S0["Own rules or signals · data preflight"]
    S1["Decision maker · research card, trial roles and Test budget"]
    S2["Executor · universe, entry, exit and independent risk controls"]
    S3{"Baseline account passes?"}
    S4["Dev exploration · freeze alternatives and matched controls"]
    S5["Out-of-sample comparison · adopt, reject or retain the baseline"]
    S6["Audit · attribution, integrity checks, evidence grade and flags"]
    S7["Strategy decision · close, watch or activate"]
    S8["Optional independent review · proposed"]
    S9["Forward shadow review · monthly evidence"]
    S0 --> S1 --> S2 --> S3
    S3 -->|Repair data or execution| S0
    S3 -->|Yes| S4 --> S5 --> S6 --> S7
    S4 -->|Stop rule reached| S7
    S7 -->|New study| S1
    S7 -->|Watch or active| S9 --> S6
    S7 -.-> S8
  end
  F6 -.->|Optional frozen signals and manifest| S2
  S7 -.->|Optional attribution or request| F0
  style FR fill:#edf8f4,stroke:#00705e,color:#12263c
  style SR fill:#eef5ff,stroke:#2057a4,color:#12263c
```

</details>

两套系统各自管理任务、切分、验收和归档。需要协作时，因子端可按[交接协议](specs/research-handoff.md)提供冻结的定义或预测，策略端可以反馈归因或提出研究请求。接收方核对可知时点和已见样本后，自行决定是否采用。

| 角色 | 因子系统 | 策略系统 | 当前状态 |
| --- | --- | --- | --- |
| 决策者 | 提出因子假设，决定筛验、入库与研究去向 | 提出策略假设，决定规则、对照、定案与研究去向 | 两套现行工作流各有依据 |
| 执行者 | 公式、因子统计、工程检查与因子档案 | 策略实现、账户审计、客观底表与策略档案 | 有对应工程组件 |
| 可选审核者 | 独立抽检因子证据 | 独立抽检策略证据 | 待接入角色设计，尚无独立调度实现 |

角色之间用决策单和执行回执交接。启用独立审核者时，另附签发单。分工理由见 [角色说明](docs/02-roles-and-models.md)。

**使用者自备数据。** 仓库不含作者的数据库连接、行情、研究实测、预测、交易记录或训练参数包。图示描述研究规范，公开源码覆盖可复用组件和两组关键工序示例。[实现范围与限制](docs/09-known-limitations.md)逐项列出使用条件。

## 策略规范 v9.2 有什么变化

一次模型对照和一次策略准入回答不同的问题。前者按预登记指标判断改动是否值得保留，结果不确定时沿用简单基线。后者先核对数据和成交，再根据合并样本外证据划分 E0–E3，检查三类红旗，单列容量和小账户等使用条件。详见[四层设计与对照](docs/05-strategy-layers.md)和[策略准入](docs/06-audit-and-archive.md)。

## 从哪里开始

| 独立入口 | 内容 |
| --- | --- |
| **[进入因子研究系统](docs/03-factor-research.md)** | 因子假设、公式、筛验与资产管理；[因子规范](specs/factor-research.md) |
| **[进入策略研发系统](docs/05-strategy-layers.md)** | 研究登记卡、四层设计、对照与分级准入，见[策略规范 v9.2](specs/strategy-research.md) |
| [两系统总览](docs/01-pipeline-overview.md) | 各自闭环、责任边界与可选接口 |
| [可选跨线对接](specs/research-handoff.md) | 因子资产/预测交付、策略归因反馈与请求 |
| [核心代码](engine/README.md) | 两套系统按需使用的计算、账户、审计和归档组件 |
| [角色与交接](agents/README.md) | 各系统内的职责契约、技能与空白模板 |
| [自备数据](docs/07-bring-your-own-data.md) | 数据格式、字段约定、接口清单 |
| [两组案例](examples/README.md) | 因子定义与季度训练分别展示对应工序 |
| [环境与验证](docs/08-environment.md) | 依赖、GPU 与平台条件、测试入口 |
| [已知限制](docs/09-known-limitations.md) | 未通用化或未验证的部分 |

## 工程上的重点

- **各自的研究决策可追踪。** 每套系统独立冻结方向、切分、预算和停止条件，分别记录偏差及阶段去向。
- **因子有用途和生命周期。** 因子系统提供相关性、分桶、聚类与取池组件，区分选股、风险和拥挤度用途；完整私有库登记入口不公开。
- **策略分四层审视。** 策略系统独立解释选池、入场、离场和风控，区分交易物理约束与策略软约束，并进行公平对照。
- **用账本约束策略叙事。** 撮合保留费用、持仓和未报价估值口径，审计核对现金流、ST 买入、退市与个股盈亏。
- **可选对接有明确边界。** 接收工件时核对数据版本、方向、可知时点、已见范围与适用用途；接收方保留自己的任务、切分和验收责任。

这些是本项目的系统组织与工程实现重点；PBO、CSCV、DSR、Ridge 等统计方法有各自的既有来源，见 [方法来源](PROVENANCE.md)。

## 阅读与使用

1. 根据目标选择因子或策略入口，并在该系统自己的决策单中锁定范围、样本与验收口径。
2. 按 [环境说明](docs/08-environment.md) 和 [数据契约](docs/07-bring-your-own-data.md) 准备本系统所需输入及依赖。
3. 阅读对应 [案例](examples/README.md)，确认固定参数与覆盖范围，再组装需要的组件。已有 [测试](tests/README.md) 使用合成输入，不需要作者数据库。
4. 只有需要另一系统的资产或帮助时，再通过跨线协议交接；任一端的通过结论不能代替另一端自己的验收。

[English](README.en.md) · [文档目录](docs/README.md) · [版本记录](CHANGELOG.md)
