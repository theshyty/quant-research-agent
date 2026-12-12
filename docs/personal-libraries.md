# 用自己的文件登记因子或策略

用过原项目正式库的人可以继续使用已有的看板和汇总表。这里的两个命令面向从空目录开始的使用者，**按需选一端即可**。它们只在指定位置保存个人记录。已有资料无需迁移，也不要在正式库中初始化个人库。

## 已有数据库或研究结果

先选一端。打开[因子输入说明](factor-reports.md)或[策略输入说明](strategy-reports.md)，根据下面的示例生成一份字段齐全的合成数据。所有 `--out` 都用新目录。已有个人库跳过 `init`。

| 需求 | 使用的命令 | 文件放在哪里 |
| --- | --- | --- |
| 看输入表长什么样 | `demo-source` | 新目录下的 `report.json` 和它引用的合成文件 |
| 从自有数据库导出完整报表 | `render` | 指定的 `--out` 目录，不写个人库 |
| 保留多次研究结果 | `init` 一次，之后每次 `add` | 指定的 `--library` 目录 |
| 手里只有文字、诊断或净值 | 本页下方的单条或批量登记 | 仍用本端原版看板和表格，缺失处留空或提示 |

```sh
python -m engine.factor_library demo-source --out runs/factor-source
python -m engine.factor_library render --input runs/factor-source/report.json --out runs/factor-report
```

```sh
python -m engine.strategy_library demo-source --out runs/strategy-source
python -m engine.strategy_library render --input runs/strategy-source/report.json --out runs/strategy-report
```

自己的数据库可以沿用。将相应的查询结果按字段说明导出到自己的目录，修改 `report.json` 的相对路径和版本，再把命令中的 `--input` 换成这份文件。也可以直接传包含它的目录。若要在 Python 内接入，按对应手册调用数据转换和渲染函数。勿把连接凭证、真实库或已生成的报表提交到公共仓库。

需要把完整结果登记在个人库时，将下方案例的 `--input` 改为自己的 `report.json`。一份完整清单按**一个全库版本**计入 `added`，该版本的成员数见 `current_members`。`count` 是当前版本的成员数加上独立登记的记录数。`list` 可查看原始标识和 `report_versions`。`show --id ... --version ...` 可查历史成员。

- 完整清单记录的是同一时点的全库结果。更新前改成新的字符串 `version`，重新登记完整清单。看板采用最后一次新登记的全库版本，旧版仍可查询或从快照单独导出。不会把不同日期的相关矩阵拼在一起。
- 单独登记的公式和规则会保留。同一标识和版本不能同时用作独立记录和全库成员。原始结果不足时，不会把诊断数据标成正式通过，也不会把任意分组收益写成 G10。
- `dashboard.html` 始终使用该端原版模板。因子端同时生成 `因子总表_v9.xlsx`。策略端同时生成 `策略库汇总总表.csv` 和 `策略库汇总总表.md`。用表格程序打开 CSV 时请把标识列设为文本。HTML 可以离线阅读。
- 旧个人库可直接运行本页最后的 `export-dashboard` 刷新。先备份旧文件。手工修改过的导出表请另存到库目录外，防止与下次导出同名。

## 先试一条定义

从[仓库根目录](08-environment.md)运行。只登记和查看基础记录需要带 `sqlite3` 的 Python 3.11+ 和支持 JavaScript 的浏览器。使用完整输入先按[安装指南](08-environment.md)准备四个基础包。下面两组路径和首页相同，已有目录请跳过 `init`。

**因子库**可以只收公式，不要求有回测。

```sh
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input examples/factor_record.json
python -m engine.factor_library show --library data/factors --id example-factor --version 1
```

**策略库**可以只收规则，不要求有因子记录。

```sh
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input examples/strategy_record.json
python -m engine.strategy_library show --library data/strategies --id example-strategy --version 1
```

打开 `data/factors/dashboard.html` 或 `data/strategies/dashboard.html`，搜索名称或筛选标签。每次登记后重新打开或刷新。空库和只有定义的记录不会填上虚构绩效。页面可以离线阅读。网页、数据库和导出文件都含自己的资料，请保存在本机。

## 换成你的记录

把[因子 JSON](../examples/factor_record.json)或[策略 JSON](../examples/strategy_record.json)复制到自己的 `data/` 目录，替换示例值和标签。真实记录将 `synthetic` 改为 `false`。不确定来源时省略该项。单条用对象，多条用对象数组。重新执行对应的 `add`，把 `--input` 改为自己的文件。

| 字段 | 适用范围 | 如何填写 |
| --- | --- | --- |
| `id`、`version`、`name` | 两端必填 | 非空字符串。标识与版本合起来区分同一库中的记录，版本写成 `"1"` |
| `formula`、`direction`、`horizon` | 因子必填 | 公式或定义引用文本，方向为整数 1 或 -1，期限为正整数交易日。登记不会执行公式 |
| `rules` | 策略必填 | 规则或规则文件的文字引用。引用文件由自己保存 |
| `start`、`end` | 两端可选 | 成对提供，YYYY-MM-DD。附结果时自动从因子输入窗口或策略 Dev 窗口补齐，冲突时报错 |
| `tags`、`source`、`notes`、`synthetic` | 两端可选 | 字符串数组、来源、备注、是否合成。空值直接省略 |
| `benchmark`、`cost` | 策略可选 | 文本写清基准、费用及滑点口径 |
| `roles`、`selected` | 策略可选 | 成对填写，如 `{"A":"candidate","B":"candidate","Base":"baseline"}` 和 `"A"`。另可用 `diagnostic`。附报告时可由报告补齐 |
| `statistics_version` | 策略可选 | `v9.3` 或 `v9.2`。提供时须与附带报告一致；旧记录省略该字段仍可读取，不会补写改变原指纹 |
| `summary_file` | 因子可选 | [因子评估](README.md#factor)生成的 `summary.json`，方向和期限须一致 |
| `report_file` | 策略可选 | [策略诊断](README.md#strategy)生成的 `report.json`，同时核对角色、所选候选和样本信息 |
| `nav_file` | 策略可选 | UTF-8 CSV，仅 `date,nav` 两列。日期唯一且递增，净值为正有限数，允许期初点 |

三个 `*_file` 使用**相对于记录文件的路径**，附件必须位于该文件同级或子目录。例如 `data/my-factor.json` 中写 `"summary_file":"eval/summary.json"`，实际读取 `data/eval/summary.json`。读取后将内容和摘要保存进记录。曲线是使用者提供的独立资料，程序不从净值反推成交或鉴定它与报告出自同一账户。保存前应自行核对日期、交易规则和来源。

已有完整演示结果时，[因子回放](factor-replay.md)或[策略回放](strategy-replay.md)生成的 `records.json` 已写好相对路径。保持其目录结构，直接把它交给同一端的 `add`。

v9.3 策略报告可以只有一个候选，也可以包含多条完全相同的收益路径。个人库核对原候选数、`path_map`、去重路径数、有效试验数和完整开发日期。只有一条不同路径时，`pbo_cscv.pbo` 必须为 `null`，`pbo_unavailable_reason` 为 `single_unique_path`；这表示无法做排名比较，不表示 PBO 为零或免做留出检查。相对基准失效概率和同一赢家绝对亏损概率分别保存，F2 按相对计数核对。基准名称与记录冲突时停止登记。

原版策略看板的“候选诊断”会展示统计版本、基准、路径映射及 PBO 缺项原因。没有版本字段的旧报告按 v9.2 原口径标注，原始内容与附件摘要保留。混合新旧记录的快照可以备份和恢复，不会用新版统计覆盖历史结果；缺少基准和研究证据也不会因个人登记而升级结论。

### 手头是表格

可以从 Excel 另存为 UTF-8 CSV，按下列示例调整列名。数值标识和版本请按文本保存，防止前导零丢失。多个标签用竖线分隔。含逗号的内容按 CSV 规则加双引号。两个示例分别保存。

```csv
id,version,name,formula,direction,horizon,tags,synthetic
F01,1,示例一,1-close[t]/close[t-1],1,5,反转|日线,true
F02,1,示例二,volume[t],-1,3,量能,true
```

```csv
id,version,name,rules,benchmark,cost,synthetic
S01,1,示例组合,每月首日按前日名单等权,合成等权,未测算,true
```

用同一条 `add` 命令把 `--input` 换成 CSV 文件。不会解析任意 HTML 或直接导入带格式的工作簿。相同内容再次提交计作 `unchanged`，同一标识和版本的内容有变化须换版本。整批中一条不合格，整批不写入。

## 查看、备份与恢复

以下以因子库为例。策略库将模块名换为 `engine.strategy_library`，库目录、备份名和恢复目录也应分开。

```sh
python -m engine.factor_library list --library data/factors
python -m engine.factor_library validate --library data/factors
python -m engine.factor_library export --library data/factors --output data/factors.snapshot.json
python -m engine.factor_library init --library data/restored-factors
python -m engine.factor_library add --library data/restored-factors --input data/factors.snapshot.json
python -m engine.factor_library validate --library data/restored-factors
```

需要单独查看已备份的历史全库版本时，用 `render --input data/factors.snapshot.json --version V1 --out runs/history`，把 `V1` 换成 `list` 返回的版本。快照中的独立记录会同时展示。

`personal.sqlite3` 保存本库数据。`export` 写入一个新文件，已有文件请换名。快照包含独立记录、登记时内嵌的统计及曲线和已保存的全部全库版本，不含原始行情、模型或其他路径引用的文件。迁移时请另外保存那些原始材料。SHA-256 用于核对规范化内容的一致性，不能证明作者身份或研究结论。

| 看到的结果 | 怎么处理 |
| --- | --- |
| 退出码 0，`status` 为 `ok` | 查看 `count`、本次 `added` 和 `unchanged`。校验时 `dashboard_current` 应为 `true` |
| 退出码 2 | 按提示检查路径、库类型、版本、缺失字段或快照摘要。不要改数据库内部字段 |
| 退出码 3，`dashboard_failed` | 若 `committed` 为 `true`，登记已保存。先用 `list` 核对，排除文件占用或权限问题，查看 `outputs` 和 `pending`，再重建整套报表 |

```sh
python -m engine.factor_library export-dashboard --library data/factors
python -m engine.strategy_library export-dashboard --library data/strategies
```

只执行已有库对应的那行。若同名文件为其他资料或用户已修改的表格，请先移到库目录外保存。升级后可用以上命令刷新旧页面和配套表格。**个人登记只归档资料**。诊断分级、正式研究准入与独立审核仍需另行完成，`research_authorization` 始终为 `false`。
