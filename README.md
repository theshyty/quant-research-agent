# Quant Research Agent

这里有两套可以独立使用的 A 股量化研究工具。**因子端**检验分数是否有预测能力，**策略端**比较不同交易方案的费后表现。两端都可以从自己的文件开始。需要交换预测时，再使用交接工具。

[中文操作指南](docs/README.md) · [English](README.en.md) · [因子研究规范 v9](specs/factor-research.md) · [策略研发规范 v9.2](specs/strategy-research.md)

## 先跑一个例子

在仓库根目录打开终端，使用 Python 3.11 或更高版本。第一行安装基本依赖，后面三行**任选一行**。示例只使用合成数据，普通 CPU 即可，无需数据库、显卡或模型密钥。

```sh
python -m pip install -r requirements.txt
python -m engine.factor_eval demo --out runs/factor-demo
python -m engine.strategy_eval demo --out runs/strategy-demo
python -m engine.handoff demo --out runs/handoff-demo
```

| 想做什么 | 换成自己的文件 | 最先看什么 |
| --- | --- | --- |
| [评估因子](docs/README.md#factor) | 替换 `input.csv` 中的分数、标签和资格 | `daily_ic.csv` 中每日的 IC 和共同样本数 |
| [诊断策略](docs/README.md#strategy) | 提供 `trials.csv`、`roles.json`，指定待审候选 | `report.json` 中有多少候选、实际用了哪些日期 |
| [交换冻结信号](specs/research-handoff.md#exchange) | 提供 `predictions.csv` 和 `input_manifest.json` | 接收方核对文件指纹、信号时钟和已见样本 |
| [使用自己的 Agent](docs/README.md#agent) | 选用对应系统的角色说明，复制空白决策单 | 每次执行的回执、偏差和待决事项 |

示例会把输入样本和结果一起放到指定目录。每次运行请换一个新目录，避免覆盖旧结果。真实数据、连接凭证、模型权重与实测档案均留在使用者一侧。[研究流程和代码覆盖范围](docs/09-known-limitations.md)分别列明。

## 两套系统怎样工作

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

## 策略规范 v9.2 有什么变化

一次模型对照和一次策略准入回答不同的问题。前者按预登记指标判断改动是否值得保留，结果不确定时沿用简单基线。后者先核对数据和成交，再根据合并样本外证据划分 E0–E3，检查三类红旗，单列容量和小账户等使用条件。详见[四层设计与对照](docs/05-strategy-layers.md)和[策略准入](docs/06-audit-and-archive.md)。

## 深入了解

[工程组件](engine/README.md) · [两组实现案例](examples/README.md) · [角色与交接模板](agents/README.md) · [完整文档目录](docs/README.md) · [方法来源](PROVENANCE.md) · [版本记录](CHANGELOG.md)

[因子研究](docs/03-factor-research.md)包括假设、公式和样本外检查。[因子资产](docs/04-factor-assets.md)说明如何管理用途、相关性与生命周期。策略系统使用自己的输入和证据，交接只传递双方约定的工件。

选择现有案例时，先核对[因子定义](examples/factor_batch/README.md)中的方向和数据字段，或[滚动训练](examples/strategy_batch/README.md)中的固定日期和训练条件。希望换掉数据又保留计算时，请先用上方的操作示例。
