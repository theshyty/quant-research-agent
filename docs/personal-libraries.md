# 用自己的文件登记因子或策略

用过原项目正式库的人可以继续使用已有的看板和汇总表。这里的两个命令面向从空目录开始的使用者，**按需选一端即可**。它们只在指定位置保存个人记录。已有资料无需迁移，也不要在正式库中初始化个人库。

## 先试一条定义

从[仓库根目录](08-environment.md)运行。只登记和查看需要 Python 3.11+ 自带的 `sqlite3` 和一款能运行 JavaScript 的浏览器，无需数据库服务、Excel、Node 或模型账号。下面两组路径和首页相同，已有目录请跳过 `init`。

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
| `summary_file` | 因子可选 | [因子评估](README.md#factor)生成的 `summary.json`，方向和期限须一致 |
| `report_file` | 策略可选 | [策略诊断](README.md#strategy)生成的 `report.json`，同时核对角色、所选候选和样本信息 |
| `nav_file` | 策略可选 | UTF-8 CSV，仅 `date,nav` 两列。日期唯一且递增，净值为正有限数，允许期初点 |

三个 `*_file` 使用**相对于记录文件的路径**，附件必须位于该文件同级或子目录。例如 `data/my-factor.json` 中写 `"summary_file":"eval/summary.json"`，实际读取 `data/eval/summary.json`。读取后将内容和摘要保存进记录。曲线是使用者提供的独立资料，程序不从净值反推成交或鉴定它与报告出自同一账户。保存前应自行核对日期、交易规则和来源。

已有完整演示结果时，[因子回放](factor-replay.md)或[策略回放](strategy-replay.md)生成的 `records.json` 已写好相对路径。保持其目录结构，直接把它交给同一端的 `add`。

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

`personal.sqlite3` 保存本库数据。`export` 写入一个新文件，已有文件请换名。快照包含定义和登记时内嵌的统计及曲线，不含原始行情、模型或其他路径引用的文件。迁移时请另外保存那些原始材料。SHA-256 用于核对规范化内容的一致性，不能证明作者身份或研究结论。

| 看到的结果 | 怎么处理 |
| --- | --- |
| 退出码 0，`status` 为 `ok` | 查看 `count`、本次 `added` 和 `unchanged`。校验时 `dashboard_current` 应为 `true` |
| 退出码 2 | 按提示检查路径、库类型、版本、缺失字段或快照摘要。不要改数据库内部字段 |
| 退出码 3，`dashboard_failed` | 若 `committed` 为 `true`，登记已保存。先用 `list` 核对，排除文件占用或权限问题，再重建看板 |

```sh
python -m engine.factor_library export-dashboard --library data/factors
python -m engine.strategy_library export-dashboard --library data/strategies
```

只执行已有库对应的那行。若同名 HTML 属于其他文件，先另存原件，程序不会直接覆盖。升级展示模板后，可用以上命令刷新旧页面。**个人登记只归档资料**。诊断分级、正式研究准入与独立审核仍需另行完成，`research_authorization` 始终为 `false`。
