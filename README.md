# Quant Research Agent

这里有两套可以独立使用的 A 股量化研究工具。**因子端**检验分数是否有预测能力，**策略端**比较不同交易方案的费后表现。两端都可以从自己的文件开始。需要交换预测时，再使用交接工具。

[中文操作指南](docs/README.md) · [English](README.en.md) · [因子研究规范 v9](specs/factor-research.md) · [策略研发规范 v9.2](specs/strategy-research.md)

## 下载后怎样运行

[下载 main 分支 ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip)，解压后进入包含 `requirements.txt` 的目录。普通 CPU、64 位 Python 3.11+ 即可，推荐 3.12。按 [Windows / macOS / Linux 安装步骤](docs/08-environment.md)执行 `python -m pip install -r requirements.txt`。无需连接作者的数据库，也无需模型密钥、GPU、Node 或安装 Excel。

## 先用合成数据看完整报表

因子端和策略端各自使用原版看板和报表生成代码。下面任选一组。第一行创建可以替换的数据样例，第二行初始化自己的空库，第三行登记整份结果并自动更新报表。**已有个人库请跳过 `init`**。示例、数据库和生成的文件都保存在本机。

### 因子库

```sh
python -m engine.factor_library demo-source --out runs/factor-source
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-source/report.json
```

打开 `data/factors/dashboard.html` 查看因子分组、逐月热力图、期限衰减、相关簇和用途。`data/factors/因子总表_v9.xlsx` 包含综合体检、逐月 RankIC、逐月 G10 超额、动态相关性簇和策略分桶推荐池五张表。[接入自己的因子数据](docs/factor-reports.md)

### 策略库

```sh
python -m engine.strategy_library demo-source --out runs/strategy-source
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-source/report.json
```

打开 `data/strategies/dashboard.html` 查看各资金档位、账户窗口、净值、回撤和审计信息。汇总表以 `策略库汇总总表.csv` 和 `策略库汇总总表.md` 存在同一目录。[接入自己的策略数据](docs/strategy-reports.md)

**已有自己的库**，可把读取结果对齐样例字段，修改本端 `report.json` 中的相对路径，执行 `render` 直接生成报表。无需再建 SQLite 库。以下命令也可先用刚才的样例试运行。

```sh
python -m engine.factor_library render --input runs/factor-source/report.json --out runs/factor-report
python -m engine.strategy_library render --input runs/strategy-source/report.json --out runs/strategy-report
```

[个人库操作手册](docs/personal-libraries.md)讲解如何保留已有登记、输入单条公式或规则、更新版本、备份和恢复。缺少研究证据时，原版页面和表格只展示已提供的内容。页面按输入口径展示，个人登记不会自动晋升为已验证研究。

## 从行情开始试一轮

以下回放分别模拟一轮预设任务。任选一项即可，`--out` 每次使用新目录。检查 `receipt.json` 后，可把上面 `add` 命令的 `--input` 换成本轮生成的 `records.json`。

```sh
python -m engine.factor_replay demo --out runs/factor-replay
python -m engine.strategy_replay demo --out runs/strategy-replay
```

- [因子示例](docs/factor-replay.md)特意安排一个候选历史长度不足，回执记录一项成功和一项失败。
- [策略示例](docs/strategy-replay.md)在同一段行情中独立回放两个候选和一个基线。逐笔执行和费后收益分别在 `orders.csv` 和 `trials.csv`。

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
