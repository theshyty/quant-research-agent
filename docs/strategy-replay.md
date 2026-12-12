# 策略端单轮账户回放

从一份任务单和逐日行情开始，得到各方案的成交、费后收益、候选诊断和一条可登记的策略记录。全程使用本地 CPU。默认演示独立生成行情，不查因子库，也不读取信号包。

## 先试一轮

在仓库根目录运行。每次 `--out` 都指定尚不存在的目录。

```bash
python -m engine.strategy_replay demo --out runs/strategy-replay
python -m engine.strategy_replay run --task runs/strategy-replay/task.json --out runs/strategy-repeat
```

第一条命令生成固定种子的虚构行情和预设规则，并明确写入 `statistics_version=v9.3`。第二条读取原任务，重放同一轮。四个证券代码仅作示例，工作日序列未按交易所假期调整。A、B 各对两只不同证券设置 45% 目标权重，Base 对四只各配 22.5%。任务单在回放前指定 A。两个候选与一个基线账户各自从 100 万元现金开始，按相同的 120 个执行日独立记账。相对诊断使用行情中的独立基准点位，Base 账户不替代这条基准。

成功时进程返回 0，`receipt.json` 显示 `status=completed`，`report.json` 显示 `status=diagnostics_only`。`research_authorization=false` 始终保留。示范用预设输入展示决策与执行的分工，不调用模型，不自动选优、发起下一轮或签发准入。

| 产物 | 如何核对 |
| --- | --- |
| `task.json` | 决策者、事前选定列、行情来源与指纹、执行窗口、成本及规则的可重放副本。`run` 会重写指向原输入的相对路径，跨盘时保留完整路径。 |
| `market.csv` | 仅 `demo` 生成。141 个工作日，前 21 日供历史计算。`run` 直接使用自备文件。 |
| `receipt.json` | 输入摘要、决定、统计版本、各臂成交数和费用、ST 检查、估值、未成交数、未完成强退及容量代理口径；失败阶段、停止原因与下一步所需决定。 |
| `orders.csv` | 逐笔成交。`signal_date` 为 T，`trade_date` 为下一个交易日。`fee` 为总费用，已含 `commission`。`capacity_observations` 为本次容量估算使用的有效历史日数。 |
| `unfilled.csv` | 报价、状态、限价或容量受阻的尝试，含 `reason`、指定 `execution_clock` 及是否属于挂起强退的 `forced_exit`。零记录时仍输出表头。 |
| `pending_exits.csv` | 回放结束仍未完成的 ST 强退：账户臂、证券、剩余股数和截至日期。不会把部分成交记作已清仓。 |
| `trials.csv`、`roles.json` | 全部方案同窗费后日收益小数及角色。默认 120 行，列为 `date,A,B,Base`。基线及诊断列保留，但不计候选试验数。 |
| `benchmark.csv` | `date,benchmark_return`，将输入基准点位从首笔交易前锚点转为同窗日收益。v9.3 用它计算候选超额。 |
| `report.json` | 开发期诊断，保存 `statistics_version`、基准及 `path_map`。v9.3 分开报告相对基准失效概率、同一赢家绝对亏损概率；F2 只用前者。仅一条不同收益路径时排名 PBO 为 `null`，留出检查仍执行。`admission` 为空。 |
| `nav.csv` | `date,nav` 两列。选中臂的净值含前一交易日的期初 1，示例共 121 行。逐日变动率应与 `trials.csv` 的选中列相符。 |
| `records.json` | 包含一条策略记录的数组。指定选中臂，保留完整角色表，以相对路径引用报告与净值。移动时三份文件保存在一起。 |

核对后可自行登记到[个人策略库](personal-libraries.md)。新库只初始化一次。相同标识和版本已有其他内容时，应先在任务单中更新版本并重新回放。

```bash
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-replay/records.json
```

## 更换行情和规则

复制示范任务单到自己的目录，例如 `inputs/task.json`。保留示例中的字段结构。决策者改好规则、成本、窗口与输入文件指纹后再交给执行器。

```bash
python -m engine.strategy_replay run --task inputs/task.json --out runs/strategy-own
```

### 任务单

| 字段 | 约定 |
| --- | --- |
| `schema`、`decision`、`decision_by` | 分别填 `strategy-replay-v1`、`replay_once`、决策者或冻结方案来源。未明确要求执行一次时停止。 |
| `id`、`version`、`name`、`synthetic` | 稳定标识、字符串版本、名称和合成标志。演示保留布尔值 `true`。使用自有非合成输入时填 `false`。 |
| `market`、`market_sha256`、`benchmark` | CSV 或 Parquet 路径、文件原始字节的 SHA-256 小写摘要、基准名称。输入相对路径按任务单所在目录解析。 |
| `first_trade_date`、`last_trade_date`、`test` | 开发期首末执行日，均含当天。`test` 通常填 `null`，也可填冻结的未来 Test 闭区间，例如 `["2024-07-01","2024-08-30"]`。必须晚于整个开发期。本工具不运行该 Test。 |
| `statistics_version` | 新任务显式填 `v9.3`；省略或填 `v9.2` 时使用旧统计口径。报告保留实际版本。 |
| `arms`、`selected`、`blocks` | 每个方案填 `role` 和 `weights`。v9.3 至少一个 `candidate`，可另加 `baseline`、`diagnostic`；v9.2 至少两个候选和一个基线账户。`selected` 只能选候选。`blocks` 为 12 或 16，每块至少 5 日。v9.3 保留全日历，并按完整收益路径去重；v9.2 保留原来从开头裁去不足整块余数的做法。 |
| `account` | 资金、预留现金比例、单笔金额门槛、佣金率和最低佣金、滑点倍数、成交参与率与开盘时钟。以示例的键名为准。 |
| `signal` | 独立运行填 `null`。可选的证券信号映射见下节。 |

方案名使用英文字母、数字、下划线，可在首字符后使用点或连字符。`date`、`window`、`excess` 为保留名。`weights` 是证券代码到目标权重小数的映射，例如 `{"000001":0.3,"600001":0.45}`。每天按整组目标调整，未列证券目标为零。权重须非负，合计不超过 1 减现金预留比例。只读取声明式参数，不执行任务单中的脚本。

在 PowerShell 中计算行情文件摘要。

```powershell
(Get-FileHash -LiteralPath inputs/market.csv -Algorithm SHA256).Hash.ToLowerInvariant()
```

在 macOS 或 Linux 可用 `shasum -a 256 inputs/market.csv`，取首段十六进制字符串。摘要按文件字节计算，重新编码或改换行符也会改变结果。

### 行情长表

每个交易日、每个证券恰好一行。提供执行日及至少首个执行日前一交易日，建议保留至少 20 个交易日供成交额计算。每个交易日须覆盖相同的证券集合，不能把缺行当作停牌。成交资格须来自撮合时可知的信息，不能用收盘后才确定的状态替代。

此单轮入口接收**预先截好的开发期文件**，会解析整个 CSV 或 Parquet。内部按 `last_trade_date` 截取返回数据，不能据此证明文件后段从未被读取。请在自己的数据端先限制日期，不把 Test 或其他未获准窗口放入这份文件。

| 列 | 口径 |
| --- | --- |
| `date`、`sid` | 联合主键。日期 `YYYY-MM-DD`，证券代码为字符串，保留前导零。 |
| `open`、`close` | 对应证券当日开盘及收盘价，人民币元。已知值须为同口径的正数；缺开盘价留下未成交，缺收盘价的持仓进入未报价估值，不换成另一时钟报价。 |
| `limit_up`、`limit_down` | 实际当日涨跌停价格，单位元。缺失时拒绝相应方向成交并记录原因；已知的倒置及价格越界会停止。数值 0 仅用于使用者已核实的无限价情形，不能代替未知值。 |
| `total_turnover` | 当日成交额，人民币元。容量取截至 T 的最近 20 日有效历史均值 × 10%，再乘参与率；至少一条有效历史，缺失时不补固定容量。T+1 全天成交额不能决定开盘买单。 |
| `eligible`、`traded`、`is_st` | 0 或 1，分别表示具备买入资格、可交易、处于 ST 等禁止买入状态。未知值请先核实。停牌日标记 `traded=0` 并提供可追溯的参考价格。 |
| `benchmark` | 交易日基准点位，正数，同日每个证券行一致。不得填成日收益率。 |

该回放入口只支持 `execution_clock=open`。底层 `engine.account.simulator` 也接受 `vwap` 或 `close`；直接调用时必须提供对应的 `avg_price` 或 `close`，缺 VWAP 不回退到开盘。三者均为日线代理，不能当成专用竞价实测。

账户保留双层 ST 检查、整手、T+1、限价与成交上限。强退也受容量限制，开盘跌停后不会因收盘恢复就追认成交，未完成部分持续挂起。佣金、日期税费、滑点和冲击均从现金扣除。选中策略与其他方案同样按未报价持仓归零的估值下界计算费后收益，回放收益的金额下限保留 1 元。不可成交时实际持仓可偏离目标。成交清单不含完整核账所需的六项费用及优先级，独立核账仍需原始明细。

`unfilled.csv` 的常见原因是 `missing_open_price`、`not_traded`、`st`、`ineligible`、`missing_limit_up/down`、`limit_up/down`、`no_capacity`。它记录撮合边界受阻，不把低于最小金额或整手的目标自动视为已发委托。文件校验不能证明行情来源、公司行为处理、交易日历或历史可得性。

旧任务和记录仍可读取，旧统计版本会明确标记。账户执行修复对新回放统一生效；逐字节复现旧实现应使用生成旧结果时对应的 Git 提交。旧报告和快照不会被重新计算或改写为 v9.3。

## 可选接收证券信号

下面两条命令演示主动接入。只试策略端时可以完全跳过。

```bash
python -m engine.handoff demo --out runs/handoff
python -m engine.strategy_replay demo --bundle runs/handoff/bundle --out runs/strategy-linked
```

示范包中两天的证券分数按 `horizon=5` 过滤。每个信号日按分数降序、代码升序取首名，下一交易日开盘仅为该证券设置 80% 目标。无信号日恢复原预设权重。期限用于筛选信号，不会自动延长持仓。`signal_targets.csv` 给出信号日、执行日、时间边界、代码和目标，实际成交另看 `orders.csv`。

使用自己的包时，复制联动任务单中的 `signal` 对象。指定 `bundle`、候选 `arm`、正整数 `horizon` 和 `weight`，填写独立核实的 `view_version` 与 `view_sha256`。`manifest_sha256` 填整个 `manifest.json` 文件的字节摘要，可用上面的命令换文件名计算。清单内部的同名字段只覆盖清单签名内容，两者口径不同。

接收器复用 `handoff.read` 核对文件、用途 `development`、证券及期限。所有入选期限的行都要在各自下一交易日北京时间 09:30 前或恰好此时可用，包含排名落后的行。信号日没有下一执行日、证券缺失、时间过早、提供的 Test 与已见区间重叠或已见范围未知时，回放停止。未提供 Test 时不作独立性判断。交接文件检查与策略端逐行时钟核对是两步，分别查看回执的 `inputs.handoff` 与 `execution.signal_days_checked`。

## 失败与停止

已有输出目录会被拒绝，不会覆盖。新建目录后发生的输入或回放错误返回退出码 2，查看 `receipt.json` 的 `failures`、`stop_reason` 和 `next_decision`。定位输入、指纹、窗口或时钟问题后，由决策者另发任务并选一个新目录。失败目录不可用来登记。任务完成也会停止，不会根据回放成绩自行改规则。
