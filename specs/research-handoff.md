# 因子系统与策略系统的可选对接协议

[时点及目标](../docs/research-controls.md)随说明材料一起交接。另列财报可用日、估值时钟、最长信息窗口、预测期、实际持有期和当时有效的比较成员。保护研究附底仓和预登记代价。待审单不作为在役许可。

本协议只在双方选择交换研究工件时启用。因子系统与策略系统分别拥有任务、决策者和执行者、样本切分、资产库、验收、归档和结论，互不构成启动或结案的前置环节。策略系统可使用自主假设、自备信号和交易规则。

[开始交接](#exchange) · [数据格式](../docs/07-bring-your-own-data.md) · [使用说明](../docs/README.md) · [工具源码](../engine/handoff.py)

![Optional signal exchange with verification and return paths](../docs/assets/handoff.svg)

## 1. 双方先约定什么

接收的是指定的冻结工件及证据，不是对方数据库、运行目录或后续研究任务。

| 对接对象 | 归属与核对内容 |
| --- | --- |
| 冻结行情视图 | 各自配置；核对版本与指纹、字段和单位、交易日/证券轴、可知时点及覆盖区间。原窗口 `2021-01-04 ~ 2026-12-03` 仅为历史约定，不要求统一窗口 |
| 基准 | 各自声明收益定义、复权、日历与可用区间；原主相对基准为中证1000全收益 `H00852` |
| 因子定义与预测 | 发送方说明身份及版本、方向、期限、有效范围、已见样本和用途；接收方自主决定是否使用，不要求信号只能来自因子系统 |
| 因子交付档案 | 发送方保留冻结的 `manifest.json`、float32＋zstd `predictions.parquet` 和交付说明，不交付 GB 级明文预测 JSON |
| 策略研究档案 | 策略系统保留自己的源码、冻结配置、双界净值/回撤和结论；反馈哪些材料由双方约定 |
| 问题反馈 | 各自保留任务与回执，可交换文件或只读引用；反馈不自动重启研究 |
| 试验与血缘台账 | 各自登记交付标识、版本及指纹引用，不要求合并台账 |

两边可复用相同的数据适配函数，但不用访问同一数据库。下面的交接工具只处理显式指定的文件，不读取行情视图、不启动另一系统。

<a id="exchange"></a>

## 2. 用合成数据走一遍

在仓库根目录、已按[环境说明](../docs/08-environment.md)安装依赖的环境运行。`demo` 和 `pack` 的输出目录必须不存在；重复演示时换一个新名称。以下数据、时钟、视图版本和指纹全部来自工具生成的合成例子。

```text
python -m engine.handoff demo --out runs/handoff-demo
python -m engine.handoff pack --input runs/handoff-demo/predictions.csv --manifest runs/handoff-demo/input_manifest.json --out runs/delivery-demo
python -m engine.handoff verify --bundle runs/delivery-demo --view-version synthetic-view-v1 --view-sha256 5cf087426e9012a18961ef0351f0b100d1bf0611a68dd0ab0a16adccda6e21f8 --purpose independent_validation --test-start 2024-01-08 --test-end 2024-01-09
python -m engine.handoff read --bundle runs/delivery-demo --purpose development --start 2024-01-08 --end 2024-01-08 --horizon 5 --sid 000001 --use-at 2024-01-09T09:30:00+08:00 --output runs/handoff-score.csv
```

`demo` 生成可编辑的 `predictions.csv`、`input_manifest.json`，并在 `bundle/` 下生成一个完整交接包。第二条命令演示从这两份输入重新打包。最后一条按**开发用途**读取一天、一只证券的分数；若要读取独立验证数据，还应在 `read` 中传入与 `verify` 相同的可信视图、用途和 Test 条件。

每个包都包含以下三项，原始输入不会被覆盖：

| 文件 | 内容 |
| --- | --- |
| `manifest.json` | 发送方声明，以及工具生成的预测指纹、清单校验和、行数、日期范围、期限、存储类型 |
| `predictions.parquet` | 信号长表，`score` 实际存为 float32，各列使用 zstd 压缩 |
| `交付说明.md` | 字段与单位、主键、视图与预测指纹的区别、使用边界和手动反馈模板 |

## 3. 换成自己的输入

换批次时更改输入路径、新的 `delivery_id`、真实来源清单、预测表和新输出目录。真实交付件留在自己的存储位置，不提交到公开仓库。可将两份输入放在 `data/`，例如：

```text
python -m engine.handoff pack --input data/predictions.csv --manifest data/manifest.json --out runs/delivery-001
```

输入预测也可为 `.parquet` 或 `.pq`。`pack` 不计算分数、不训练模型、不自动改方向。清单可从演示生成的 `input_manifest.json` 修改；下面是字段示意，尖括号必须换成真实值：

```json
{
  "schema_version": "v9",
  "delivery_id": "delivery-001",
  "view_version": "<源数据版本>",
  "view_sha256": "<冻结视图的64位十六进制SHA-256>",
  "factor_ids": ["<信号或因子标识及版本>"],
  "bucket": "alpha_rank",
  "lifecycle_status": "<真实登记状态>",
  "pit_status": "unknown",
  "seen_range": ["<训练、选型及校准的最早已见日>", "<最后已见日>"],
  "supported_use": ["development", "strategy_research"],
  "direction": 1
}
```

`schema_version` 固定为 `v9`，`direction` 固定为整数 `1`，表示发送前已对齐为高分看多。其余字段都要核对，示例中的分桶和用途不自动适合自己的信号。`factor_ids`、`supported_use` 必须是非空且不重复的字符串数组；用途名称由双方约定，接收时精确匹配。`lifecycle_status`、`pit_status` 为非空的真实状态声明，工具不认证这些声明。

`seen_range` 是涵盖训练、选型、参数校准等**全部已见样本的保守闭区间**，日期为 `YYYY-MM-DD`；未知时填 JSON `null`。不连续的多个已见区间目前用其覆盖区间保守表示。未知状态不能伪装成已通过，也不能把较早的已见样本删掉来通过 Test 核验。

### 预测表字段

| 字段 | 类型与单位 | 要求 |
| --- | --- | --- |
| `signal_date` | `YYYY-MM-DD` | 分数所属信号日；工具检查有效日期，不认证交易日历 |
| `sid` | 字符串或空 | 证券级填写稳定标识，保留前导零；市场级留空 |
| `scope_id` | 字符串或空 | 市场级必须填写适用市场或范围；纯证券表可省略此列 |
| `score` | 有限数值 | 输出转换为 float32；不接受缺失、无穷或超出 float32 范围的值，不用零填缺失 |
| `horizon` | 正整数，交易日 | 对应标签期限；不在接收时改成另一期限 |
| `available_at` | 含 UTC 偏移的 ISO 时间 | 声明的实际可知时刻；其本地日期不能早于 `signal_date` |
| `earliest_use_at` | 含 UTC 偏移的 ISO 时间 | 声明的最早允许使用时刻，不得早于 `available_at` |

工具在原协议核心列外要求 `available_at` 和 `earliest_use_at`，以核对声明时钟的先后关系。以下仅展示格式，第二行是市场级信号：

```csv
signal_date,sid,scope_id,score,horizon,available_at,earliest_use_at
2024-01-08,000001,,0.25,5,2024-01-08T16:00:00+08:00,2024-01-09T09:30:00+08:00
2024-01-08,,market-all,0.30,5,2024-01-08T16:00:00+08:00,2024-01-09T09:30:00+08:00
```

证券级主键为 `signal_date + sid + horizon`；市场级为 `signal_date + scope_id + horizon`。多条独立信号若共用这些键，应分包交付，当前工具不接受新增信号列。未来收益标签、订单和其他额外列也会被拒绝。CSV 按字符串读取证券代码；Parquet 中若已经存成整数，须在源端修正身份映射，工具不会猜测并补零。

## 4. 接收方校验与读取

`verify` 和 `read` 共用以下接收条件，只有 `read` 另支持 `--output`：

| 参数 | 核对或选择什么 |
| --- | --- |
| `--view-version`、`--view-sha256` | 与接收方通过可信渠道取得的预期版本/指纹比较；不要仅抄收到的清单来声称已独立核实来源 |
| `--purpose` | 本次用途必须在 `supported_use` 中 |
| `--test-start`、`--test-end` | 必须成对提供；与 `seen_range` 按闭区间检查重叠，边界相接也算重叠 |
| `--start`、`--end` | 筛选信号日，含边界且不能超出预测日期范围；与 Test 窗口参数是两回事 |
| `--horizon` | 只读取指定期限；无匹配记录则失败 |
| `--sid` 或 `--scope-id` | 互斥；分别选择某证券或某范围的市场级信号 |
| `--use-at` | 接收方具体拟用时刻，必须含 UTC 偏移；不得早于任一已选记录的 `earliest_use_at` |

校验成功返回退出码 `0` 和 `status: file_checks_passed`；失败返回退出码 `2` 与明确原因。未提供可信视图信息、用途、Test 或具体拟用时刻时，报告会列出尚未核对的事项。`seen_overlap: null` 表示未核对，不是无重叠。即使全部提供并通过，`research_authorization` 也始终为 `false`。

`read` 不带 `--output` 时打印报告和前 5 行预览；带参数时写入新的 CSV/Parquet 文件，拒绝覆盖。程序中可直接取得 DataFrame，无需逐个子实验复制包：

```python
from engine.handoff import read

scores = read("runs/delivery-demo", purpose="development", horizon=5, sid="000001")
receipt = scores.attrs["handoff_verification"]
score_table = scores.pivot(index="signal_date", columns="sid", values="score")
```

API 的接收参数与 CLI 对应，例如 `expected_view_version`、`expected_view_sha256`、`test_start`、`test_end`、`use_at`。`read` 先完成同一套校验，再返回长表。分数如何转成持仓、权重和订单由策略系统自己决定；市场级分数不能未经映射就当作证券分数。

### 常见失败与回退

| 结果 | 怎样处理 |
| --- | --- |
| 缺字段、重复键、方向错误或无效分数 | 发送方修正原始输入并用新交付 ID 重新打包；不要在接收端翻方向或填零掩盖问题 |
| 清单/预测指纹改变，或视图版本不匹配 | 停用该副本，对照可信原件；不要改校验和来绕过检查 |
| 已见区间与 Test 重叠 | 不能作为该窗口的独立证据，退回或另行确定未见窗口；若只作开发，明确开发用途并记录决定，不再声称该窗独立 |
| `seen_range` 未知且提供了 Test | 补充来源证据，或明确仅开发使用；工具不提供跳过 Test 冲突的开关 |
| 拟用时刻过早、日期/期限/标识无匹配 | 核对任务选择与信号时钟，不能提前使用或擅改期限 |
| 输出目录或文件已存在 | 保留旧交付，选择新路径；工具不负责覆盖或清理 |

实际 Parquet 类型、压缩和主键会被检查，但仍需接收方核实交易日历、证券映射、逐日覆盖率、真实生成记录及 PIT。Test 超出预测覆盖范围会给出提醒，不据此生成完整窗口的证据。清单校验和可发现内容改变，不能证明发送方身份；视图指纹也不会触发对数据源的读取。

## 5. 手动接收与反馈

将核验报告和决定写入自己的[执行回执](../agents/handoff_templates/execution-receipt.md)。发送方补充覆盖缺口、校准范围、字段口径及反馈位置；生成的说明不会自动拥有这些研究证据。

```text
交付 ID 与版本    <填写>
视图、预测、清单指纹    <分别填写>
目标用途与期限    <填写>
信号可知时间与拟下单时间    <填写>
已见区间与冻结窗口    <交集及处理>
表格核对    <行数、覆盖区间、重复键、缺失和无法映射的代码数>
接收决定    <可接收 / 仅开发使用 / 待补证 / 退回>
待核查现象    <预期、实际、影响范围和样例主键>
发送方回复    <结论、修订交付 ID 或维持原版的理由>
```

因子端负责预测有效性、多头排序与校准、半衰期、覆盖率和时点边界；策略端负责持股数、权重、换仓、ST 执行、仓位与成本。收益不理想时，先区分交易摩擦与信号衰减：费用和换手由策略端处理，上游排序或时点问题再反馈。工具不派发退单、不自动修复或启动研究，是否开展新任务由各自系统决定。
