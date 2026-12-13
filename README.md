# Quant Research Agent

**面向 A 股日线研究的两套独立工具**　[English](README.en.md) · [下载 ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip) · [安装说明](docs/08-environment.md) · [中文操作手册](docs/README.md)

一个因子在已有组合里还能增加多少信息？一条策略在计入交易成本、重复试验和样本外表现后，还值得继续研究吗？

**因子端**把公式、交易日切分、快筛记录和分用途证据放在同一条研究流程里。**策略端**从自己的交易规则或账户收益出发，检查候选是否重复、选择过程是否稳定、样本外证据能支持什么结论。两端可分别运行，只有需要传递信号时才使用[交接包](specs/research-handoff.md)。

人或外部 Agent 负责提出假设、指定主判据和批准关键步骤。程序执行已定义的计算、核对证据并记录停止原因。演练无需模型密钥、作者数据库、GPU 或交易账户。

## 把研究交给 Agent 之前，先准备什么

**只想体验流程**，可以[下载 ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip)，按下方说明安装依赖并[运行示例](#下载后先运行一个示例)。演练自带数据，无需先搭论文库或配置模型密钥。

**准备做自己的研究**，先选一个问题，按起点准备材料。

| 想完成的工作 | 先准备什么 | 入口 |
| --- | --- | --- |
| 检验已有因子 | 按日期与证券对齐的分数、可选范围、未来收益及其成熟日 | [因子验证](docs/factor-workflow.md) |
| 从行情计算因子 | 交易日历、历史股票池、量价、复权、交易状态和公式所需的其他字段 | [因子回放](docs/factor-replay.md) |
| 检验交易规则 | 带日期的目标权重、可成交价格、交易限制、费用、初始资金和基准 | [账户回放](docs/strategy-replay.md) |
| 比较已有策略 | 同一日期轴的账户费后日收益、基准日收益和各账户角色 | [策略诊断](docs/README.md#strategy) |

使用公告和基本面时，逐版本记录当时最早可知的时点。季度截止日无法说明哪一天能用这份财报。可对照[数据格式](docs/07-bring-your-own-data.md)与[信息时钟示例](docs/research-controls.md)。

### 让下一轮研究能接着上一轮往下做

1. **整理论文和研报。** 做文献驱动的研究时，从一篇相关论文、券商研报或公开方法开始。给每个思路留一张可检索的研究卡，写明出处、页码或公式、市场和样本、经济解释、所需字段及近似处理。公开脚本不会自动读取论文。
2. **准备已有成果。** 因子保留定义、版本、用途、生效日期和检验结果。对齐日期和股票范围后再比较近邻，检查加入或替换后有没有增量。策略先定一个简单对照，双方使用相同的成交和费用规则。
3. **事前约定检验方式。** 写下预期方向、持有期、开发段、留出段、成本和停止条件，明确谁能查看留出结果，谁能批准入库。
4. **分配角色。** 研究者提出不同解释，执行者实现公式、运行检查，结果交回决策者再决定下一轮。可以让 Gemini 发散思考，GPT 或 Codex 执行，也可以自行安排人员和模型。策略终审由使用者负责。

安装依赖后，任选一条命令生成空白模板。每次选择新的输出目录。

```sh
python -m engine.factors init --out runs/my-factor-study
python -m engine.strategies init --out runs/my-strategy-study
```

因子先填 `candidate.json`、`view.json`、`split.json`。策略先填 `initial_card.json`、`plan.json`、`accounts.json`。再接入自己的数据，按[协作说明](agents/README.md)分配角色。

仓库提供研究脚本与证据检查。需要无人值守连续运行时，自行配置调度、模型连接、使用预算和停止条件。请将私有数据、论文笔记、模型权重和访问凭证保存在仓库之外。

[新版用法与可复算示例](docs/research-controls.md) · [英文说明](docs/research-controls.en.md)

| 手里的问题 | 可直接核查的结果 |
| --- | --- |
| 二十日信息预测三天，算短线吗？ | 最长信息窗口、事前预测期、调仓与实际持有分别记录。新公式接近旧成员时比较增配和替换 |
| 近期才有效，或者一年只触发几次呢？ | 先选稳定、近期或事件路线。重叠触发分开计数，缺样本留观察，抽检也覆盖落选者 |
| 保护底仓值得让出多少收益？ | 对齐账户日期，比较深度回撤、下跌日与年化代价。可选模型、离场与仓位逐组复算 |


![Separate factor and daily strategy workflows with optional verified signal exchange](docs/assets/pipeline.svg)

[因子六阶段](docs/assets/factor-research.svg) · [因子验证与用途](docs/assets/factor-validation.svg) · [策略六阶段](docs/assets/strategy-research.svg) · [策略证据判定](docs/assets/strategy-admission.svg) · [信号交接](docs/assets/handoff.svg)

## 下载后先运行一个示例

解压后进入包含 `requirements.txt` 的目录，在独立的 64 位 Python 3.11+ 环境中安装依赖，推荐 3.12。普通 CPU 即可。输出使用新目录，原有研究文件留在本机。

```sh
python -m pip install -r requirements.txt
```

下载后可双击 `docs/workflows.html` 离线切换六张英文图、查看对应命令。GitHub 网页上可直接点击上方的 SVG。

### 我想检验一个因子

```sh
python -m engine.factors demo --out runs/factor-study
```

先看 `runs/factor-study/receipt.json`，再按[因子操作指南](docs/factor-workflow.md)核对切分、公式、有效标签和快筛完成记录。两份合成分数中一份通过、一份未通过，两份都进入抽检。`records.json` 可供个人登记。演练会拒绝未获批准的 Test 请求，前向验证须等冻结后的新样本。

<details>
<summary>展开因子研究与分类验证两张细图</summary>

![Factor stages, commands and reasons to pause](docs/assets/factor-research.svg)

![Four factor categories, evidence checks and six independent use lists](docs/assets/factor-validation.svg)

</details>

### 我想复核一组日线策略

```sh
python -m engine.strategies demo --out runs/strategy-study
```

依次查看 `screen.json`、`dev.json`、`seal.json` 和 `review.json`。合成示例在开发阶段获选，最终停在 **watch**。账户只持有一只虚构股票，剔除它后无法再验证组合。示例因此给 F1 极值检验保留了明确的阻断标记。演练不会登记正式策略。[策略操作指南](docs/strategy-workflow.md)

<details>
<summary>展开策略开发与 v9.3 证据判定两张细图</summary>

![Strategy research, account inputs and the sealed review](docs/assets/strategy-research.svg)

![Strategy v9.3 review gates, blockers and decisions](docs/assets/strategy-admission.svg)

</details>

## 从已有材料开始

新建研究时，把对应演练命令的 `demo` 换成 `init`，把 `--out` 改成新的工作目录。按操作指南在副本里填写自己的数据来源、决定编号和审核材料。

| 我已经有 | 从这里进入 | 最先核对 |
| --- | --- | --- |
| 公式、交易日历和候选清单 | [因子研究](docs/factor-workflow.md) | 方向、主期限、成熟日、同期对照和切分版本 |
| 分数、标签和研究资格 | [截面评分](docs/README.md#factor) | 每日共同样本数、Rank IC 和分组表现 |
| 价格和一组预设表达 | [单轮因子回放](docs/factor-replay.md) | 每条候选的成功或失败原因 |
| 目标权重、行情和成交条件 | [单轮策略回放](docs/strategy-replay.md) | T+1、指定时钟、受阻原因、费用和净值 |
| 已有多个账户的费后日收益 | [开发诊断](docs/README.md#strategy) | 角色、同窗基准、唯一路径、相对和绝对留出结果 |
| 已有研究卡和样本外底表 | [策略复核](docs/strategy-workflow.md) | 开发提名、封存指纹、证据等级和红旗 |
| 因子或策略库 | [个人登记与报表](docs/personal-libraries.md) | 已有库可直接生成，旧个人库可重建或恢复 |
| 自己的 Agent | [研究分工与交接](agents/README.md) | 谁做决定、谁执行、谁复核、缺什么证据要停 |

## 把研究结果留在自己的库里

`demo-source` 生成完整的合成报表输入。换成个人数据后，保留字段、主键、单位和相对文件名。已有个人库请跳过 `init`。单条定义、回放摘要和完整研究档案都能登记，缺少的指标保留空值。

| 系统 | 入库后自动刷新 | 数据接入 |
| --- | --- | --- |
| 因子 | 离线看板与五页 Excel，含月度 Rank IC、最高组超额、相关簇和分用途推荐 | [五项输入与 Python 读取示例](docs/factor-reports.md) |
| 策略 | 离线看板、汇总 CSV 和 Markdown，按已提供的资金档、窗口、净值及审计材料展示 | [策略档案与曲线映射](docs/strategy-reports.md) |

<details>
<summary>查看两端的入库和直接生成命令</summary>

已有自建库时，准备 `report.json` 和相应结果文件，执行相应的 `render` 即可。下面每组最后一行演示直接生成到另一个目录。

```sh
python -m engine.factor_library demo-source --out runs/factor-source
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-source/report.json
python -m engine.factor_library render --input runs/factor-source/report.json --out runs/factor-report
```

```sh
python -m engine.strategy_library demo-source --out runs/strategy-source
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-source/report.json
python -m engine.strategy_library render --input runs/strategy-source/report.json --out runs/strategy-report
```

打开所选输出目录里的 `dashboard.html`。登记结果保存在个人目录，不会自动取得研究资格。

</details>

## 研究边界与实现

- **因子研究**区分历史诊断、开发抽检和冻结后的前向验证。推荐池逐用途筛选，没有固定数量。风险、拥挤与市场状态有各自的证据要求。[因子规范](specs/factor-research.md)
- **策略研究**使用 v9.3 的开发选优与复核规则。单一路径没有排名 PBO。F2 考察同一赢家留出期的超额失效，绝对亏损另列。旧记录按 [v9.2](specs/strategy-v92.md) 复算。[主规程](specs/strategy-research.md) · [准入决策表](specs/strategy-admission.md)
- **自动化范围**包括预设回放、研究步骤核验和报表生成。真实行情、可知时点、完整交易账本、独立研究判断和正式批准由使用者负责。软件没有连接券商或自动下单的入口。[已知边界](docs/09-known-limitations.md)

[源码地图](engine/README.md) · [示例](examples/README.md) · [合成测试](tests/README.md) · [方法来源](PROVENANCE.md) · [更新记录](CHANGELOG.md)
