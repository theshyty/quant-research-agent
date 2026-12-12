# 从合成行情重放一个因子任务

这个入口在因子端读取冻结任务单，按预设定义计算分数与成熟标签，生成评估、失败回执和可登记记录。它不调用模型，也不自行产生或扩展研究方向。运行时无需接入策略系统或作者的数据。

## 先运行合成示例

在公开仓库根目录，使用已经安装[基础依赖](08-environment.md)的 Python 运行以下命令。

```text
python -m engine.factor_replay demo --out runs/factor-replay
```

输出目录必须不存在。演示包含 80 个合成日期、12 个虚构证券标识，以及两个事前写在任务单中的候选：一日反转可完成计算。另一个需要 400 日回看，在这份输入中失败。**成功只表示工程计算完成，不表示因子有效或达到正式准入。** 合成日期使用普通工作日序列，不是交易所日历。

无需修改核心源码，可以直接重放生成的任务单：

```text
python -m engine.factor_replay run --task runs/factor-replay/task.json --out runs/factor-replay-again
```

命令完成后查看 `receipt.json`。预期为 `successful=1`、`failed=1`，失败原因是回看历史不足。只要至少一个候选完成，退出码为 0。全部候选失败时退出码为 1，但仍写回执和空的登记数组。任务缺失、格式错误、输入无效或输出目录已存在时退出码为 2，不自行补写研究方案。

## 输出文件

| 路径 | 内容 |
| --- | --- |
| `task.json` | 冻结任务单，行情路径已改为同目录副本，可直接再次 `run` |
| `market.csv` 或 `market.parquet` / `market.pq` | 输入文件的字节副本，方便独立重放 |
| `receipt.json` | 任务与输入指纹、候选执行状态、失败原因、观察窗口、下一步所需决策 |
| `records.json` | 仅成功候选的个人库登记数组。不会直接写任何库 |
| `candidates/01/input.csv` | 分数、标签、资格，以及标签成熟、原因和计划进出日期 |
| `candidates/01/summary.json` 等 | [因子评估入口](../engine/factor_eval.py) 的汇总、每日 IC、分组观测收益与覆盖数 |

候选子目录按任务单顺序编号。失败候选没有成功登记，也不会借用其他候选的汇总。候选输出失败时，已有部分产物保留，并在能够写出的回执中说明。若任务快照或回执本身写入失败，命令报错，可能仅留下部分文件。更换新目录再重放，不覆盖或删除旧证据。

## 换成自己的任务和行情

先复制生成的任务单到自己的输入目录，再修改其中需要变化的字段。程序只执行提供者声明已授权的离线任务。`execution_authorized=true` 是任务记录，不代替外部审批或正式研究授权。

| 任务字段 | 含义 |
| --- | --- |
| `schema_version` / `mode` | 固定为 `1` / `offline_replay` |
| `task_id` / `hypothesis` | 自己的任务标识与待检验假设。修改文字不会自动生成公式 |
| `execution_authorized` | 明确允许执行本次预设任务，必须为 `true` |
| `synthetic` | 输入是否为合成数据。替换为真实来源时须如实改为 `false` |
| `market_file` | CSV 或 Parquet。相对路径以任务单所在目录为基准，也可使用自己指定的绝对路径 |
| `fields` | 将逻辑字段 `date/sid/open/close/eligible/action_blocked` 映射到输入表头 |
| `window.start/end` | 本次信号评价区间，必须是输入中存在的日期 |
| `window.as_of` | 能用于形成成熟标签的观察截止日，必须满足 `start ≤ end ≤ as_of` |
| `groups` | 分组数，整数且至少为 2 |
| `candidates` | 预设候选数组。不支持任意代码或可执行表达式 |

每个候选完整保留 `id/version/name/kind/field/lookback/direction/horizon/tags/notes`。文字字段须为无首尾空白的非空字符串，标识与版本在同一任务中组合唯一。任务单 JSON 出现重复键即拒绝执行。`field` 选择逻辑 `open` 或 `close`。`direction` 为事前确定的 `1` 或 `-1`。`horizon` 是正整数交易日。

| `kind` | 实际分数 | 参数 |
| --- | --- | --- |
| `past_return` | `price[T] / price[T-lookback] - 1` | `lookback` 为正整数 |
| `one_day_reversal` | `-(price[T] / price[T-1] - 1)` | `lookback` 必须为 1，复用现有反转函数 |

方向只在评价时乘分数，不能按结果自动翻转。任务中未列出的候选不会被尝试。未知选项、负回看和未经支持的公式直接拒绝。

行情一行代表一个日期、一个证券，主键是映射后的 `date + sid`。字段按以下约定准备。

- `date` 使用 `YYYY-MM-DD`，或 Parquet 无时区午夜日期列。`sid` 使用字符串并保留前导零。
- `open/close` 是与研究定义一致、同一复权口径的正价格。缺失留空，不能使用 0 或无穷替代。
- `eligible` 是当时可用的资格声明。`action_blocked` 表示公司行动处理不确定等阻断情况。两列必须提供无缺失布尔值或整数 0/1，不由程序猜测交易资格。
- 保留完整交易日期轴以及所需回看历史。缺失证券日期行不参与资格，并按未知公司行动处理。程序不能凭一个行情文件证明日历完整、历史复权正确或所有字段都满足可知时点。

CSV 接受 UTF-8 与 UTF-8 BOM。Parquet 中的证券字段也必须是字符串。基础示例仅用 CPU，不导入 Torch，不需要模型密钥。

## 标签、时点与失败边界

固定标签使用 `fixed_h_valuation`。信号在 `T`，计划 `T+1` 开盘进入、`T+1+H` 开盘估值，收益为两个复权开盘价之比减 1。标签视图截到 `as_of`。到期端点不在观察范围、端点缺价或路径存在公司行动阻断时，标签保持缺失。`input.csv` 同时保留 `label_reason`、`entry_date`、`exit_date` 和 `label_mature`。未成熟尾部不会填成零。

分数只从 `T` 及以前的指定价格计算，评分视图最多到 `window.end`。输入文件会完整读取和取指纹，截止日过滤发生在内存视图中，**这不是正式研究所要求的物理隔离服务**。任何正式 Train/Dev/Test 方案仍需由决策者另行冻结和授权。这里不会生成切分、依据标签挑选候选或继续下一轮。

没有共同有效标签、没有可计算分数或所有日 IC 都不可定义的候选记为失败。其余成功候选即使 IC 为负也保留原方向和结果，不自动宣称淘汰或有效。分组收益是组内已观测标签均值，必须同时看覆盖数，不是扣费可交易回测。

## 登记自己的因子库

只在空目录初始化一次[个人因子库](personal-libraries.md)，已有个人库直接执行第二行。

```text
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-replay/records.json
```

`records.json` 是数组，每条只含 `id`、`version`、`name`、`formula`、`direction`、`horizon`、`start`、`end`、`tags`、`source`、`notes`、`synthetic`、`summary_file`。起止日期直接来自该候选评估汇总。`summary_file` 相对 `records.json` 所在目录解析。保留完整输出目录后再登记，不能只移动 JSON 而丢失证据。

个人登记与正式准入分开，库命令不会把示例写入作者的生产库。回执明确要求决策者核对失败原因、确认后续研究或登记动作。重放器到此停止。

Python 调用可使用 `demo(out)`、`run_task(task_file, out)`，两者返回已写入的回执。这里的验证仅覆盖合成输入和工程行为。真实数据质量、因子经济意义和未实测平台均不据此作保证。
