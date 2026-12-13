# 从示例换成自己的文件

[先选研究目标和比较方式](research-controls.md) · [English guide](research-controls.en.md)

**[因子评估](#factor) · [策略诊断](#strategy) · [可选信号交接](../specs/research-handoff.md#exchange) · [行情与交易规则](#market) · [模型包](#model) · [Agent 分工](#agent)**

## 下载后选一条路径

先按[运行环境](08-environment.md)核对 Python、浏览器和操作系统。只登记自己的资料可以跳过数值依赖。以下路径相互独立。

| 起点 | 入口 | 预期产物 |
| --- | --- | --- |
| 想开始一项因子研究 | [因子六阶段](factor-workflow.md) | 切分、预检、抽检、配对诊断、用途、前向登记 |
| 想复核一批策略 | [策略六阶段](strategy-workflow.md) | 登记卡、抽检、Dev 结果、封存指纹、复核报告 |
| 有行情，想从预设候选算因子 | [因子回放](factor-replay.md) | 逐候选统计、失败原因、可登记记录 |
| 有行情和目标权重，想做账户回放 | [策略回放](strategy-replay.md) | 成交、净值、试验角色和诊断 |
| 已有自己的因子库或策略库 | [因子结果接入](factor-reports.md)或[策略结果接入](strategy-reports.md) | 直接生成原版 HTML，因子端带五页 Excel，策略端带汇总 CSV 与 Markdown |
| 有现成公式、规则或评估报告 | [个人库](personal-libraries.md) | 各自的 SQLite 文件、离线看板与可迁移快照 |
| 有现成分数或收益 | [因子评估](#factor) 或 [策略诊断](#strategy) | 不必回放行情即可计算统计 |

## 第一次使用

从 GitHub 下载并解压，或在终端执行下面两行。已有仓库时跳过下载。把终端切到能看到 `requirements.txt`、`engine/` 和 `README.md` 的目录。

```sh
git clone https://github.com/theshyty/quant-research-agent.git
cd quant-research-agent
```

在自己的 Python 3.11+ 环境中执行一次 `python -m pip install -r requirements.txt`。[基本依赖](../requirements.txt)只包括 NumPy、pandas、SciPy、PyArrow。下面的例子独立运行，任选一项。命令中的 `python` 应指向安装这些包的解释器。

- `demo` 生成一份可替换的合成输入。先查看输出，再复制输入到自己的工作目录。
- `run` 读取你指定的文件。示例路径可换成带引号的绝对路径。演练使用新目录。分阶段命令如要求 `--out` 指向文件，请按相应指南给出新文件名。
- 保持自己的数据库和真实文件在本机。使用下文的文件入口时不必编写数据库适配器，也不用改 `configs/`。本文中日期为 YYYY-MM-DD，收益用小数表示，0.01 表示 1%。

<a id="factor"></a>

## 因子评估

**先看样例。** 一个因子、一个预测期限对应一张表。要检查的核心是同一天分数更高的证券，后来收益是否也更高。

```sh
python -m engine.factor_eval demo --out runs/factor-demo
```

打开 `runs/factor-demo/input.csv`，可以看到 24 个日期、12 个虚构证券，共 288 行。其中末两日保留空标签，因此可以计算 IC 的日期是 22 天。空标签会保留在覆盖统计中。

**换自己的文件。** 每个 `signal_date + sid` 只能出现一次。CSV 和 Parquet 均可。

| 字段 | 来源和填写方式 |
| --- | --- |
| `signal_date` | 分数所属交易日。按信号日对齐标签，保留整天尚无标签的日期 |
| `sid` | 字符串证券代码，保留前导零，不能混用两套代码体系 |
| `score` | 信号当时可知的原始分数，缺失留空 |
| `label` | 该信号对应期限的已实现未来收益，尚未到期或无法判断时留空。不得回填为零或作为信号使用 |
| `eligible` | 可选，按信号当时的资格填写 1/0 或 true/false。提供该列时不能留空。省略时所有输入行都有资格 |

先用刚才的示例验证换文件的命令。再把 `--input` 改成你的文件，把 `--out` 改成新的目录。

```sh
python -m engine.factor_eval run --input runs/factor-demo/input.csv --horizon 5 --direction 1 --groups 3 --out runs/factor-check
```

`--horizon` 是标签对应的交易日数，不会替你移动或生成未来收益。`--direction 1` 表示事前确定高分看多，低分看多填 `-1`。程序只对分数应用一次方向。`--groups` 是每日分组数，最小为 2。

| 输出 | 第一遍先核对 |
| --- | --- |
| `daily_ic.csv` | `common` 是当日同时有资格、分数和标签的证券数。`ic` 为空时先看共同样本数及横截面是否无变化 |
| `group_counts.csv` | 各日各组的应有数量 `expected` 与实评数量 `observed`。标签缺失不应改变原分组 |
| `group_returns.csv` | 按定向分数由低到高的组均值及最高组减最低组 `high_minus_low`。缺标签不计入均值 |
| `summary.json` | 日期、覆盖率、IC 和分组汇总。HAC 使用原函数的 `max(5, H)` 滞后阶数 |

这些是信号诊断，未计入撮合、税费及不可成交的影响。核查结果后可以直接结束，无需运行策略系统。

<details>
<summary>已有 pandas 表时，直接调用 Python 函数</summary>

长表可传给 [evaluate_factor](../engine/factor_eval.py)。已有宽表时，分数和标签必须有相同的递增日期索引、相同的证券列和相同顺序。

```python
from engine.factor_eval import read_input, evaluate_factor
frame = read_input("runs/factor-demo/input.csv")
result = evaluate_factor(frame, horizon=5, direction=1, groups=3)
print(result.daily_ic[["ic", "common"]].head())
```

宽表接口见 [rank_ic、group_returns、fixed_h_valuation](../engine/screen/labels.py)。固定期标签按 T+1 到 T+1+H 的复权开盘价计算，查看 `mature` 和 `reasons` 可区分未到期与缺价。

</details>

<a id="strategy"></a>

## 策略诊断

使用自己的费后日收益、角色和基准即可复核选优过程。无需先安装或运行因子研究流程。

### 新研究用 v9.3

先生成一份完整合成账本，再单独复算其中的开发期。

```sh
python -m engine.strategies demo --out runs/strategy-study
python -m engine.strategy_eval run --version v9.3 --trials runs/strategy-study/trial_returns.parquet --roles runs/strategy-study/roles.json --selected Demo --benchmark runs/strategy-study/benchmark.csv --benchmark-name Synthetic_H00852 --out runs/strategy-diagnostic
```

打开 `runs/strategy-diagnostic/report.json`，与批次 `dev.json` 的开发期审计比较。只让候选参加选优，保留重复路径与原名的对应关系。单一有效路径可以做留出检查，排名 PBO 为空。F2 使用同一赢家的留出超额失效频率，绝对亏损另列。开发期各折按超额均值与跟踪误差之比选优。报告中的信息比率供诊断，不能当成年化收益差用于配对判胜。

独立诊断传 `date,benchmark_return` **日收益小数**。完整研究批次传 `date,H00852` **指数点位**，留好首个计算日前的锚点。按[填表说明](strategy-workflow.md)准备真实信息。缺基准或授权时保留缺口。

<details>
<summary>复现旧版 v9.2 的诊断、判胜和证据字段</summary>

下列例子、指标解释和无版本参数的旧命令仅供[历史复现](../specs/strategy-v92.md)。新研究使用上方 v9.3 命令。

```sh
python -m engine.strategy_eval demo --out runs/strategy-demo
```

打开 `runs/strategy-demo/report.json`。示例包含四个方案，只有 A 和 B 两个候选参加统计，Base 是基线，Cost 用于诊断。示例使用 120 个开发日和 80 个独立测试日，结果为 `watch`。这些数字仅用于核对程序行为。

### 只有开发期收益时

复制示例中的两份文件，替换下表内容。按你的表头指定 `--selected`，不能把基线或诊断列作为候选。

| 文件 | 怎样填写 |
| --- | --- |
| `trials.csv` 或 Parquet | 每个交易日一行，第一列 `date` 唯一递增，后面每列为一个方案的费后日收益小数。保留失败方案，日期必须对齐，无缺失。不能传价格、累计净值、涨跌布尔值或百分数文本 |
| `roles.json` | 列名到角色的映射，例如 `{"A":"candidate","B":"candidate","Base":"baseline","Cost":"diagnostic"}`。每列都要标注。若 Parquet 已带 `roles` 元数据可省略外部清单，二者同时存在时须一致 |

```sh
python -m engine.strategy_eval run --trials runs/strategy-demo/trials.csv --roles runs/strategy-demo/roles.json --selected A --out runs/dev-check
```

在 `runs/dev-check/report.json` 中核对 `selected_trial`、`roles` 和 `n_candidates`。候选至少两个。基线和诊断只留账。默认 `--blocks 12`，可选 16，每块至少 5 天。若不足整块，报告在 `pbo_cscv.trimmed_leading_days` 列明跳过的开头天数。

| 结果 | 读法 |
| --- | --- |
| `pbo_cscv.date_range`、`used_days`，`dsr.date_range`、`n_obs` | 两项计算应使用相同日期和天数 |
| `N_eff` | 根据候选收益相关矩阵折算的本批有效试验数，保留小数。基线和诊断臂不增加该数 |
| `pbo_cscv.pbo`、`prob_oos_loss`、`F2` | 前者反映排名风险，后者统计样本内赢家在样本外日均收益非正的频率。频率达到 30% 时标记 F2 |
| `dsr.dsr` | 以本批有效试验数折减的候选夏普概率。它与合并样本外评级的 `DSR_U` 用途不同 |
| `status` | 仅提供这两个输入时为 `diagnostics_only`，不推断是否能入库 |

### 已有独立验证证据时

再准备 `oos.csv` 和 `checks.json`，一起传入。可用示例文件检查格式。真实核对时用自己的审计记录逐项替换示例值和标识，移除示例的 `synthetic_only` 标志。证据不齐时请只执行上一步。

```sh
python -m engine.strategy_eval run --trials runs/strategy-demo/trials.csv --roles runs/strategy-demo/roles.json --selected A --oos runs/strategy-demo/oos.csv --checks runs/strategy-demo/checks.json --out runs/evidence-check
```

**`oos.csv`** 每日一行。按交易日升序填写 `date`、`window` 和 `excess`。窗口必须有连续的 `test`，可以在之前追加 `history`、之后追加 `forward`。各段按时间排序且不重叠。历史段早于开发期，测试段晚于开发期。不要放入 Dev 或重开的测试账户。`excess` 是指定候选相对指定基准的费后、下界日超额收益。这里也填收益小数，不能用是否跑赢的布尔值代替。

同时做对照时，在表中加入同日基线与挑战方案的**账户日净收益**列，列名与角色清单一致。在检查表中写明 `baseline` 和 `primary_metric`。可选 `annual_excess`、`information_ratio`、`sharpe` 或 `cdar`，实现约定见[策略规范 §7.3](../specs/strategy-research.md)。多个挑战者使用 Holm 校正。仅评级时，去掉基线设置和所有账户对照列。

<details>
<summary>checks.json 的每组字段怎样填写</summary>

| 需要替换的字段 | 按什么证据填写 |
| --- | --- |
| `selected`、`arms`、`research_card_sha256` | 与命令、角色清单一致，指纹来自冻结登记卡原件。程序检查格式与声明，调用者负责核对原件 |
| `st_buys`、`unverified_buys`、`delisted_at_buy_count` | 订单审计中 ST 买单、状态不可核实的买单、买入时已退市的次数 |
| `s1_unquoted_peak`、`s4_unquoted_peak`、`ledger_reconciled` | 两个主账户的未报价峰值比例及是否已独立对平账本。5% 填 0.05 |
| `embargo_rows`、`test_rows`、`history_rows`、`point_in_time_checked` | 开发阶段实际读到的隔离、测试和历史保留段行数，以及当时可知性审查结论 |
| `model_bundle`、`exemption_reason` | 核验通过填 `verified`，失败填 `failed`，有正式豁免才填 `exempt` 并给出理由 |
| `windows`、`N_test`、`benchmark` | 各样本外段对应 [首日, 末日, 观测数]，例如 `{"test":["2024-01-02","2024-04-22",80]}`。填该 Test 累计候选数和费后超额基准。缺历史段时用 `history_unavailable_reason` 说明依据 |
| `mechanism`、`primary_metric_changed_after_dev`、`predictions_checked` | 经济机制文本、看过 Dev 后是否改主判据、事前预测核查是否满足要求。无机制填空字符串，需达到 E3 条件 |
| `f1_mode`、`stock_best_1pct`、`day_best_1pct` | `shadow` 只报告，统一阈值书面生效后才填 `enforced`。两个值为剔除最优 1% 股票或交易日后、经校准的年化超额小数 |
| `s4_excess`、`top10_robust`、`top20_robust`、`lag_retention` | S4 全窗下界年化超额、两个小账户是否稳健、延迟后的超额保留率。这些结果生成部署标签 |

日期格式为 YYYY-MM-DD。布尔字段用 JSON 的 `true` 或 `false`。未知项不要用零或通过代替。

</details>

**先看 `admission.failed_gates`。** 有硬性条件不满足时，状态为 `blocked`，不给评级。通过后查看 `grade`、`red_flags`、`status_caps`、`deploy_labels` 及可选的 `comparisons`。没有历史段时 F3 为 `null`。结论为 `closed`、`watch` 或 `eligible_for_review`，后一项仍需决策者审核。程序不写策略库，`research_authorization` 始终为 `false`。详见[审计与准入](06-audit-and-archive.md)。

<details>
<summary>已有项目想直接导入统计函数，或仍在用旧命令</summary>

- [diagnose 与 assess](../engine/strategy_eval.py) 接收 pandas 表和 Python 字典。日期应为唯一、递增的索引。独立的 [trial_audit、evidence、compare、compare_many](../engine/strategy_lib/statistics.py) 可直接导入，分别提供候选审计、合并证据、单个和多个挑战者比较。
- [旧诊断命令](../engine/overfit/diagnostics.py) 将全部列视为候选。仅在无角色的旧 Parquet 账本上使用。超额夏普可加 `--metric excess_sharpe --benchmark data/benchmark_returns.csv`，基准文件列为 `date,benchmark_return`，数值为日收益小数。缺口见 `excluded_benchmark_dates`。有角色清单时用上方策略入口。

</details>

</details>

## 常见问题

| 症状 | 先检查什么 |
| --- | --- |
| 找不到 `engine` | 从仓库根目录用 `python -m` 启动，避免直接运行包内脚本 |
| 输出路径已存在 | 换一个新的 `--out`。保留上次结果以便对比 |
| 没有有效标签或 IC 为空 | 先查日期、证券代码和已成熟标签是否相交，再看截面是否只有一个值 |
| 角色、基线或窗口不匹配 | 比对 CSV 表头、角色清单、样本外分段和登记卡上的原始名称与日期，不要把诊断臂改成候选来凑数 |
| 接收方提示已见样本冲突 | 按[退回与反馈说明](../specs/research-handoff.md#exchange)核实选型区间，不能直接当作新的独立验证 |

<a id="market"></a>

## 接入行情或交易规则

- **自己的数据库**　在自己的项目中读取并映射字段，交给组件的是数据表。连接地址、密码、驱动和 SQL 都留在自己一侧。已有 pandas 表时不用编辑仓库路径配置。
- **使用参考视图**　只有选择[数组列 Parquet 格式](07-bring-your-own-data.md)时，才把 [配置样例](../configs/active_view.example.json) 另存为 `configs/active_view.json`，将 `view_dir` 指向有清单和行情文件的目录。该配置不会转换普通长表。
- **接入自己的策略**　把选池、入场、离场及风控的结果放进调用方的 `decide_fn(ctx)`，返回证券到目标权重的映射。传给[撮合器](../engine/account/simulator.py#L106-L125)的 `panel` 是同轴未复权成交价和状态，`benchmark` 是同期基准水平。返回 `nav_df`、`orders_df`、`st_buy_check` 等。基准须含首次执行前一交易日的点位。实际成交时钟、费用分项等条件见[数据接入](07-bring-your-own-data.md)。

<a id="model"></a>

## 模型核验

目录应含本仓库格式的 `model_manifest.json` 和各折参数文件。将下面的目录换成自己的包目录。

```sh
python -m engine.archive.models verify --model-dir data/my_model
python -m engine.archive.models inspect --model-dir data/my_model
```

`verify` 成功时打印包名、模型族、折数和大小，`inspect` 先核验再打印清单。核对失败先查缺失文件、相对路径、摘要和训练日期。默认预算为 50 MiB。核验通过不代表模型预测有效。

<a id="agent"></a>

## 交接任务

从[因子回放](factor-replay.md)或[策略回放](strategy-replay.md)取得本端的 `task.json`。决策者锁定输入和候选后，执行者使用本端的 `run --task` 执行一轮。`receipt.json` 留下输入指纹、运算结果或失败原因。下一步由人或外部 Agent 决定。个人入库需要单独执行 `add`。

1. 从[角色目录](../agents/README.md)选择因子或策略 Skill。将对应规范和[决策单](../agents/handoff_templates/decision-brief.md)副本交给本系统的决策者，填写本批数据来源、已见区间、允许动作和停止条件。
2. 执行者按冻结条件调用选定组件，将输入版本、参数、输出位置和未完成项写进[执行回执](../agents/handoff_templates/execution-receipt.md)。下一批复用空白模板，保留旧回执。
3. 需要互传信号时再用[交接操作](../specs/research-handoff.md#exchange)。同一个人也能按表手工交接。未接入自动调度器时，模板本身不会触发执行。

## 架构与深入阅读

**英文图示**　[离线导航](workflows.html) · [系统总览](assets/pipeline.svg) · [因子研究](assets/factor-research.svg) · [因子验证](assets/factor-validation.svg) · [策略研发](assets/strategy-research.svg) · [策略准入](assets/strategy-admission.svg) · [可选交接](assets/handoff.svg)

| 编号 | 文档 | 重点 |
| --- | --- | --- |
| 01 | [系统总览](01-pipeline-overview.md) | 两套独立闭环、可选对接与实现状态 |
| 02 | [角色与模型](02-roles-and-models.md) | 分工理由、交接契约和替换 |
| 03 | [因子研究](03-factor-research.md) | 假设、公式、样本边界与统计 |
| 04 | [因子资产](04-factor-assets.md) | 分类、相关性、聚类与取池 |
| 05 | [策略四层](05-strategy-layers.md) | v9.3 登记卡、选池、入场、离场、风控和开发对照 |
| 06 | [审计与归档](06-audit-and-archive.md) | 账本、独立性、证据等级、阻断与前向复核 |
| 07 | [自备数据](07-bring-your-own-data.md) | 字段、轴和接入点 |
| 08 | [运行环境](08-environment.md) | 依赖与验证入口 |
| 09 | [已知限制](09-known-limitations.md) | 未提供及未验证的部分 |

[返回主页](../README.md)
