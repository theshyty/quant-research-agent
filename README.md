# Quant Research Agent

这里有两套可以独立使用的 A 股量化研究工具。**因子端**检验分数是否有预测能力，**策略端**比较不同交易方案的费后表现。两端都可以从自己的文件开始。需要交换预测时，再使用交接工具。

[中文操作指南](docs/README.md) · [English](README.en.md) · [因子研究规范 v9](specs/factor-research.md) · [策略研发规范 v9.2](specs/strategy-research.md)

## 下载后怎样运行

[下载 main 分支 ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip)，解压后进入包含 `requirements.txt` 的目录。**普通 CPU、Python 3.11+ 即可跑示例**，推荐 64 位 Python 3.12。先看 [Windows / macOS / Linux 安装步骤](docs/08-environment.md)，在选好的环境运行 `python -m pip install -r requirements.txt`。示例使用合成数据，无需外接数据库、行情账号、模型密钥或 GPU。

下面**任选一组**。每组第一行就能完成一轮回放，后两行把结果存入你自己的库并生成离线网页。只想登记现有资料，可以直接使用 [JSON 或 CSV](docs/personal-libraries.md)，只需 Python 标准库和浏览器。

### 因子研究

```sh
python -m engine.factor_replay demo --out runs/factor-replay
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-replay/records.json
```

打开 **`data/factors/dashboard.html`** 查看公式、IC、覆盖率和分组统计。示例特意安排一个候选的历史长度不足，`receipt.json` 记录一项成功和一项失败，只有可计算的记录进入清单。[替换行情和因子任务单](docs/factor-replay.md)

### 策略研究

```sh
python -m engine.strategy_replay demo --out runs/strategy-replay
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-replay/records.json
```

打开 **`data/strategies/dashboard.html`** 查看规则、诊断和净值曲线。示例用同一段合成行情回放两个候选和一个基线，不读取因子库。逐笔执行和费后收益在 `orders.csv`、`trials.csv`。[替换行情、账户和目标权重](docs/strategy-replay.md)

`init` 每个库只运行一次。`--out` 每次换新目录。库和网页均留在本机。[查询、校验、备份和恢复](docs/personal-libraries.md)可分别进行。工程通过或完成个人登记均不授予研究、交易或部署权限。

## 我已经有自己的数据

| 我手头有什么 | 直接用哪个入口 | 先检查哪里 |
| --- | --- | --- |
| 因子分数、成熟标签和资格 | [`factor_eval`](docs/README.md#factor) | `daily_ic.csv` 中每日 IC 和共同样本数 |
| 费后收益矩阵、试验角色和待审候选 | [`strategy_eval`](docs/README.md#strategy) | `report.json` 中候选数和实际样本日期 |
| 希望自愿交换冻结信号 | [`handoff`](specs/research-handoff.md#exchange) | 文件指纹、信号时钟和已见样本 |
| 自己的决策者或外部 Agent | [任务单与执行回执](docs/README.md#agent) | `task.json` 约定本轮输入，`receipt.json` 记录执行结果和停止原因 |

两套回放命令能执行**预先确定的一轮任务**。研究假设和下一轮决策由人或外部 Agent 提供。下图展示完整研究流程，其中还包括需要自行接入的环节。[代码覆盖范围](docs/09-known-limitations.md) · [可复用 Python 函数](engine/README.md)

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
