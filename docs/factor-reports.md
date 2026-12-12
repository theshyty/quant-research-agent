# 用自己的数据生成原版因子报表

这里接入的是已经计算好的因子体检结果。生成器沿用原版因子页面、分用途选择和五表 Excel；它不读取作者数据库，也不会由原始行情自动补出研究结论。因子系统可以独立使用，无须先运行策略系统。

## 先运行完整合成输入

在仓库根目录执行，输出目录使用尚未存在的新路径：

```bash
python -m engine.factor_library demo-source --out runs/factor-source
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-source/report.json
```

`demo-source` 生成六个文件：清单 `report.json` 和五项统计输入。全部内容为合成数据；其中的状态、审批档位及用途字段只用于演示，不代表真实因子获准入库。`add` 登记完整快照、版本和文件指纹，并刷新本端报表。

已有同结构文件时，也可以直接生成报表：

```bash
python -m engine.factor_library render --input runs/factor-source/report.json --out runs/factor-report
```

输出为 `dashboard.html` 和 `因子总表_v9.xlsx`。HTML 内嵌数据、样式和交互，可离线打开。Excel 保留原五页：因子综合体检、逐月 RankIC 矩阵、逐月 G10 超额矩阵、动态相关性簇、策略分桶推荐池。第三页沿用原工作表名，具体最高组、基准和收益单位以输入口径及首表说明为准。

完整 Parquet 输入需要 Pandas 和 PyArrow；页面组装、已有 JSON 快照渲染、个人定义与诊断展示、Excel 写出使用标准库，不导入 Torch。Excel 无需安装 Node、Excel 或原私有生成依赖。`finish_excel` 只保留原报告的兼容收尾接口，不是通用工作簿修复工具。

## 替换输入清单

复制合成目录后修改下面五项内容，给新快照使用新的 `version`。不要求采用作者的批次或因子命名。

```json
{
  "schema": "factor-report-v1",
  "version": "my-research-2024-v1",
  "files": {
    "catalog": "catalog.json",
    "monthly_metrics": "monthly_metrics.parquet",
    "horizon_decay": "horizon_decay.parquet",
    "corr_matrix": "corr_matrix.parquet",
    "clusters": "clusters.json"
  }
}
```

五个路径必须是清单所在目录或其子目录中的相对路径；绝对路径、向上越界和解析后落在目录外的链接都会被拒绝。导入会保存每项文件的 SHA-256 和字节数。快照包含渲染所需的完整内容，恢复后不会再次读取这些源文件。文件名可以修改，但 `files` 的五个键保持不变。

## 五项输入包含什么

所有收益、覆盖率和胜率使用小数，例如 `0.01` 表示 1%；方向只能是整数 `1` 或 `-1`。RankIC 和相关系数无量纲，年化指标须由提供方按声明口径计算。缺值用 JSON `null` 或 Parquet 空值；不把无样本、未成熟标签或未完成检查填成零。原字段名中保留的 `g10`、`h00852` 是接口兼容名称，不会替使用者确认十组或某一基准。

| 文件 | 结构、主键 | 内容与关键字段 |
| --- | --- | --- |
| `catalog.json` | 对象；`factors` 中 `factor_id` 唯一 | `meta` 声明窗口、基准和统计口径；`factors` 保存因子定义、汇总统计、状态及用途证据；`yearly_metrics` 保存逐年结果 |
| `monthly_metrics.parquet` | 长表；`factor_id, month` 唯一 | 每个因子的逐月 IC、最高组收益和累计 RankIC；`month` 为 `YYYY-MM`，须落在声明窗口内 |
| `horizon_decay.parquet` | 长表；`factor_id, horizon` 唯一 | 固定方向下各正整数持有期的 IC、IR 和最高组超额 |
| `corr_matrix.parquet` | 方阵；行列均为 `factor_id` | 同一因子集合的有符号相关系数，按标识重排；有限值在 `[-1,1]`，对角为 1，矩阵对称；未知交叉相关可留空 |
| `clusters.json` | `{"clusters": [...]}`，也接受簇数组 | 每簇的编号、成员及代表；所有成员必须存在于目录，不能重复属于不同簇 |

`catalog.meta` 的最少字段是 `start`、`end`，格式为 `YYYY-MM-DD`。建议完整填写：

| 字段 | 含义 |
| --- | --- |
| `view_version` | 提供方数据版本；与清单快照版本分别记录 |
| `benchmark` | 使用的基准名称，明确没有基准时也写清楚 |
| `main_horizon` | 本份完整体检的评价期，正整数；单条不同可填 `evaluation_horizon` |
| `return_clock`、`return_aggregation` | 信号日、持有起止点、成熟标签及跨日汇总方式 |
| `recent_window` | “近 12 月”等统计实际使用的完整月份区间 |
| `ir_definition` | IR 的年化及持有期调整方式 |
| `correlation_definition`、`cluster_definition` | 相关系数的样本、算法和聚类阈值 |
| `orthogonalization` | 正交化方法及对照项；未做则明确写未提供 |
| `synthetic`、`point_in_time_certified` | 是否合成、是否由提供方完成 PIT 核验；展示不代替认证 |

`catalog.factors` 每项必需 `factor_id`、`cn_name`、`formula`、`direction`。其他字段按已有证据提供：

| 字段组 | 原字段 |
| --- | --- |
| 定义与来源 | `logic_1line`、`tags`、`parents`、`source_tier`、`transform_type`；数组字段使用字符串数组 |
| 状态与用途 | `lifecycle_status`、`lifecycle_reason`、`factor_category`、`admission_tier`、`strategy_bucket`、`allowed_uses`、`forbidden_uses`、`usage_note`、`applicable_usage` |
| 期限与条件 | `primary_horizon`、`applicable_regime`、`off_behavior`；条件用途须明确状态绑定和 `zero_weight` 关闭约定 |
| IC 体检 | `ic_mean`、`rank_ic_mean`、`ic_ir`、`rank_ic_ir`、`ic_tstat`、`rank_ic_tstat`、`monthly_ic_win_rate` |
| 近期表现 | `recent_12m_rank_ic`、`recent_12m_rank_ic_ir`、`recent_6m_rank_ic`、`recent_12m_g10_excess`、`recent_12m_month_win_rate` |
| 分组与收益 | `group_mean_returns` 按低分到高分排列，数组长度就是实际组数；`g10_excess_sharpe`、`g10_ann_return`、`g10_ann_excess_h00852`、`group_monotonicity`、`long_side_share` |
| 衰减与覆盖 | `best_horizon`、`half_life_days`、`half_life_right_censored`、`autocorr_1d`、`avg_coverage`、`group_g10_label_coverage`、`n_days`、`monthly_valid_count`、`first_valid_signal_date` |
| 风格与正交 | `style_corr_log_float_cap`、`style_corr_turnover20`、`style_corr_volatility20`、`orth_resid_rank_ic`、`orth_resid_rank_ic_ir` |
| 相关与代表 | `cluster_id`、`is_cluster_rep`、`max_corr_with_core`、`closest_core_factor_id`、`composite_score` |

`catalog.yearly_metrics` 为数组，主键 `factor_id, year`；`year` 是四位年份，另有 `rank_ic`、`rank_ic_ir`、`g10_excess_h00852`、`n_days`。Excel 年列来自实际逐年表，不固定作者的年份。

月表最少保留 `factor_id`、`month`、布尔值 `is_complete_month`；可用统计字段如下。缺少一个因子某月的观测时，矩阵留空。Excel 月列只纳入输入标记的完整月份。

| 字段 | 口径 |
| --- | --- |
| `rank_ic`、`ic` | 该月日度相关统计的汇总值 |
| `rank_ic_ir_ann`、`ic_ir_ann` | 提供方年化口径的月内 IR |
| `g10_ret`、`g10_excess_h00852`、`ls_ret` | 最高组、最高组相对声明基准、最高减最低组的收益统计 |
| `coverage`、`n_days` | 该月覆盖与有效日数 |
| `n_sessions`、`n_mature_label_sessions` | 交易日数与有成熟标签的信号日数 |
| `cumulative_rank_ic` | 截至该月的累计日度 RankIC，页面直接展示，不由月均值伪造 |
| `missing_reason` | 缺失或暖机原因；未提供时保持缺项 |

期限表使用 `factor_id`、正整数 `horizon`、`rank_ic`、`rank_ic_ir`、`ic_tstat`、`rank_ic_ir_overlap_adjusted`、`g10_excess_h00852`、`n_days`。页面只画输入提供的期限，不补出其他期限。`rank_ic_ir_overlap_adjusted` 沿用原展示语义 IR/√H；使用其他修正方法时应先调整字段或明确保持缺项。

相关矩阵可把 `factor_id` 存为 Parquet 索引或同名列。列名必须是原始因子 ID，行列集合必须一致；输入顺序可以不同。每个簇有 `cluster_id`、`n_members`、`members`、`representatives`、`mean_abs_corr`、`min_abs_corr`；代表必须属于本簇，目录中的簇与代表标志须与该表一致。缺少相关证据可提供空簇数组和仅对角为 1 的矩阵，并将目录的 `cluster_id` 留空、`is_cluster_rep` 设为 `false`。

## 用自己的读取函数返回表

先执行本页的 `demo-source` 命令。将下方代码存为仓库根目录的 `read_factors.py`，运行 `python read_factors.py`。接入数据库时，把 `read_tables` 中的五次读取换成你自己的查询，保持返回顺序、列名和单位一致。给自己的结果指定新版本和新的输出目录。凭据留在本机。

```python
import json
from pathlib import Path

import pandas as pd
from engine.report.factor_report import source_from_tables, render
from engine.report.factor_excel import workbook_bytes


def read_tables(directory):
    catalog = json.loads((directory / "catalog.json").read_bytes())
    monthly_table = pd.read_parquet(directory / "monthly_metrics.parquet")
    horizon_table = pd.read_parquet(directory / "horizon_decay.parquet")
    correlation_table = pd.read_parquet(directory / "corr_matrix.parquet")
    if "factor_id" in correlation_table.columns:
        correlation_table = correlation_table.set_index("factor_id")
    clusters = json.loads((directory / "clusters.json").read_bytes())
    return catalog, monthly_table, horizon_table, correlation_table, clusters


source = source_from_tables(*read_tables(Path("runs/factor-source")), version="synthetic-v1")
html, excel_payload = render(rows=[], source=source)
xlsx = workbook_bytes(excel_payload)
out = Path("runs/factor-python")
out.mkdir(parents=True, exist_ok=False)
(out / "dashboard.html").write_text(html, encoding="utf-8")
(out / "因子总表_v9.xlsx").write_bytes(xlsx)
```

`monthly_table`、`horizon_table` 接受 Pandas DataFrame 或字典数组。`correlation_table` 接受带因子行列标识的 DataFrame，或 `{"ids": ["F1", "F2"], "values": [[1, null], [null, 1]]}` 对应的 Python 对象（其中空值写 `None`）。`load_source(directory, manifest)` 则从五项文件构造相同快照。两条路径使用同一校验和渲染代码。

`render` 返回 HTML 文本和 `{sheets, meta}` 载荷，`workbook_bytes` 返回 XLSX 字节；调用方自行决定新文件位置。`members(source)` 返回原 `factor_id` 到原目录行的映射。快照可经 JSON 序列化保存与恢复，不依赖对象键顺序。直接调用 `demo_source(directory)` 时，目录须已存在且为空；CLI 会管理新输出目录。

## 个人记录与推荐池的边界

已有个人库的公式定义和 [单轮回放](factor-replay.md) 摘要也显示在同一张原版表。完整源保留原始 `factor_id`；个人记录显示 `id@version`，与完整源重名时增加区分后缀。不会更改登记记录的原始 ID。

例如 H7、三组的 `factor_eval` 结果，只显示该条记录自己的 RankIC、HAC t、有效天数和三组平均标签收益。它没有原版年化 IR、基准超额、月度、期限衰减或相关簇证据时，这些位置保持空白。摘要 HAC t 单列呈现，不冒充原版 NW t。定义和诊断状态为“证据待补”，不自动升为在役，也不进入推荐池。

完整源沿用原分用途规则：线性排序、树模型、风险过滤、拥挤排除、状态调节、条件选股分别选取候选。正式状态、代表、综合分、用途及相关证据均来自提供方；缺少审批档位和用途依据时不会自动入选。条件开关未知或关闭时权重为零，过滤类清单不分配线性权重。原版推荐规则中两两绝对相关严格低于 0.50 的约束保留。报表展示不执行公式或提交交易，也不重新签发研究结论。

实现见 [factor_report.py](../engine/report/factor_report.py)、[factor_usage.py](../engine/report/factor_usage.py)、[factor_payload.py](../engine/report/factor_payload.py) 和 [原版页面模板](../engine/report/factor_dashboard.html)。合成验收见 [test_factor_report.py](../tests/test_factor_report.py)；其覆盖完整源、另一窗口和分组数、标识重排、快照恢复、缺项、个人记录、路径越界和矩阵错误。
