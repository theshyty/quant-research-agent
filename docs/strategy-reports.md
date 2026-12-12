# 用自己的数据生成原版策略报表

策略端独立使用本地文件。已有策略登记、资金档结果或净值时，可以直接生成报表，也可以把结果登记到个人策略库。无需接入因子端。此处展示用户交付的结果，不运行研究、撮合或准入审核。

## 先看完整样例

在仓库根目录运行。示例使用标准库和合成数据。输入和直接输出各用一个新目录。

```bash
python -m engine.strategy_library demo-source --out runs/strategy-source
python -m engine.strategy_library render --input runs/strategy-source/report.json --out runs/strategy-report
```

打开 `runs/strategy-report/dashboard.html`。核对 2 个策略、每策略 7 档 × 4 窗结果，以及 Top10、Top20、S1、S4 的日月曲线。S2、S3、S5 有窗口指标，示例未给曲线。试试按名称检索、切换档位、净值与水下回撤、月度热力图、原始相关与纯 Alpha 相关。下方保留费用、退市与突转 ST、极值区间、个股损益、五维稳健性、模型交易设定、因子清单和来源。合成数字只用于核对版式和交互。

同目录还会生成 `策略库汇总总表.csv` 和 `策略库汇总总表.md`。CSV 保留原登记的分层列名、分析摘要与附加资金档字段，用 UTF-8 BOM 编码。可能触发表格公式的文本会加单引号。Markdown 按原版六节展示核心业绩、分窗、持仓与成本、压测与小账户、因子、区间与稳健性。附有相关矩阵时另列两张矩阵。缺数据保留空白或破折号。策略端没有独立 Excel。

## 登记后自动刷新

新库只初始化一次。已有 v5 个人库直接使用 `add`。请把 `data/strategies` 换成自己的库目录。

```bash
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-source/report.json
python -m engine.strategy_library validate --library data/strategies
python -m engine.strategy_library export-dashboard --library data/strategies
```

一份清单对应一个完整版本。相同内容重复登记不会增加版本，同版本改内容时先更换 `version`。新快照替换看板所展示的全库版本，原有个人记录仍在同一张总表。登记时保存结构化数据和附件指纹，重建看板不再访问原附件。若登记已成功但文件写入失败，关闭占用文件的程序后执行上面的 `export-dashboard`。

只有策略规则、v5 诊断或自备净值时，直接登记原个人记录即可。例如将回放产物 `runs/strategy-replay/records.json` 作为 `add --input` 的输入。表中用 `id@version` 区分个人记录，显示规则、成本、来源、合成标记、PBO、DSR、F2 等已有证据。自备净值按第一个点归一，能显示净值和回撤。未指明的资金档、费用分解、独立 Test、审计和相关性保留缺项。

## 替换输入

以 `demo-source` 产生的文件为可运行模板。清单与所有附件放在同一目录或其子目录，路径按清单所在目录解析。文件名自定，禁止绝对路径、上级目录及指向目录外的链接。登记内的 `source_files` 只作来源说明，不会据此另找批次文件。

最小 `report.json` 只需三个字段。

```json
{
  "schema": "strategy-report-v1",
  "version": "my-review-01",
  "registry": "my-registry.json"
}
```

对应的 `my-registry.json` 可先写一条定义。没有实测结果时保留空档。

```json
{
  "schema": "v9_strategy_registry_v1",
  "strategies": [
    {"strategy_id":"EX-A","strategy_name":"自备规则 A","notes":"待补充实测"}
  ]
}
```

### 清单与表的关系

| 清单字段 | 文件、键和口径 |
| --- | --- |
| `version`、`source`、`synthetic` | 版本为必填非空字符串。可补来源说明和布尔合成标记。复制样例给非合成数据时同步更新版本、来源和标记。 |
| `registry` | 必填。原版 JSON 登记对象或策略数组。`strategy_id` 是全表唯一字符串，`strategy_name` 是名称。 |
| `windows` | 可选 CSV。每行一个资金档与时间窗。主键 `strategy_id + scenario + window`。可补登记表没有的情景，不允许同窗日期、资金和已有指标冲突。 |
| `curves` | 可选映射，例如 `{"EX-A":"series/a.json"}`。每份曲线附件内的 `strategy_id` 必须与映射键一致。 |
| `benchmarks` | 可选 CSV。每日一行，`date` 唯一，`H00852` 和 `H00300` 分别为中证1000、沪深300全收益指数正点位，允许只给其中一列。按同日与锚日点位归一。 |
| `analytics` | 可选映射，例如 `{"EX-A":"audit/a.json"}`。每份 JSON 包含 `strategy_id` 和 `analytics` 对象。也可在登记行直接给出 `analytics`。两处都有时内容须一致。 |
| `correlation` | 可选 JSON 矩阵。也可在原版登记对象中提供 `correlation_matrix`。双方同时提供时内容须一致。 |
| `pruned_count` | 可选的历史移除数量，非负整数。不会自动筛选或移除策略。 |

所有日期用 `YYYY-MM-DD`。输入以已完成的账户结果为准。现金与费用以人民币元表示，收益率、回撤、占比默认用小数，亏损及水下回撤为负。`*_pct` 表示百分数，`*_pp` 表示百分点。原版指定的指数列只接受对应指数。使用其他基准时在个人记录的 `benchmark` 字段说明，原指数列留空。

### 登记和分窗

- 原版主账户 `metrics` 可分别提供 `full`、`dev`、`test_cont`、`test_standalone`。S4 的 Full 放在 `metrics.stress_50m_2x`。Top10 和 Top20 分别放在 `small_account_100w.top10`、`small_account_100w.top20`，按同名窗口组织。其他金额档可通过 `windows` 提供。
- `scenario` 接受 `top10`、`top20`、`S1` 至 `S5`。前两档是 100 万元的集中账户。S1 至 S5 依次为 1,000 万元 1 倍、1,000 万元 2 倍、5,000 万元 1 倍、5,000 万元 2 倍、1 亿元 1 倍。倍数为滑点倍数。若提供 `initial_cash_cny` 与 `slippage_mult`，须与档位相符。
- `window` 使用四个窗口名。`full` 和 `dev` 分别为全段和开发段，`test_cont` 继承连续账户，`test_standalone` 独立建账。对应 `account_mode` 分别为 `continuous` 或 `standalone`。每条已完成的 CSV 结果须有 `window_start`、`window_end`、`cagr_lower`。`anchor_date` 是净值基准日，不能晚于窗口起点。
- 常用结果列有 `cagr_upper`、`max_drawdown_lower`、`sharpe_lower`、`calmar_lower`、`excess_h00852_lower`、`excess_h00300_lower`、`turnover_ann`、`cost_cny`、`st_buys`、`unquoted_peak_ratio`。超额按同窗年化收益差，换手按年单边倍数。佣金、税、滑点等只填已有明细。最低佣金补收包含在实收佣金中。
- `split` 用 `train_start` 和 `train_end` 等成对日期标记训练、开发、隔离、测试，前缀为 `train`、`dev`、`embargo`、`test`。`trading_setup`、`model_detail`、`model_artifacts`、`factor_list`、`small_account_100w.robustness` 可按样例补全。输入的状态及各窗稳健判定只作展示，缺少材料时不会从净值推断已通过。

### 曲线、审计和矩阵

曲线文件的 `schema` 为 `v9_strategy_curves_v1`。`tiers` 用资金档名索引连续 Full 账户，每档须有对应的已测 Full 窗口。查看样例中的 `curves/SIM-A.json` 可直接核对字段结构。

| 部分 | 数据形状和缺失处理 |
| --- | --- |
| `daily` | 等长列数组。必填 `dates` 和 `nav_lower`，可附 `nav_upper`、`equity_exposure`、`H00852_nav`、`H00300_nav`。日期按键排序并与全段首末日和已提供的估值日数核对。净值以初始资金或基准锚日为 1，仓位为 0 到 1 的小数。 |
| `monthly` | 每月一条对象，键为 `month`，格式 `YYYY-MM`，必填 `nav_lower`。可附 `return_lower`、上界、指数净值和月收益、超额、`intra_month_dd_lower`、`mean_exposure`。只有月表时每月须给 `end_date`。有日表时按当月最后观测日核对月末净值。年内回撤优先用日净值，否则注明月末采样。只有日表时不补造月度明细。 |
| `analytics` | 可分别给 `interval_analytics`、`delisted_audit`、`stock_pnl_extremes`、`robustness_diagnostics`、`correlation_audit`。区间与个股行按样例嵌套，股票代码保留前导零，胜率用小数。 |
| `correlation` | `strategy_ids` 定义行列顺序，必须唯一且已经登记。`raw`、`alpha` 是同阶对称矩阵，未知元素用 `null`。`start_date`、`end_date`、`common_days` 记录共同收益日窗口。原版 Alpha 列指相对中证1000全收益的回归残差相关。 |

未提供的可选附件可直接省略对应清单键。已在清单中列出的文件找不到、策略标识错位、日期重复、窗口不一致或矩阵形状不符时，会停止并报告输入错误。请修正输入后再登记。

## 自定义读取函数

可以让自己的程序返回同结构的字典或行列表，直接传给 `load_source`。将下方示例保存为仓库根目录的 `read_strategies.py`，运行 `python read_strategies.py`。示例只提供一条策略定义，生成的明细会标明缺项。再次运行时请给 `out` 指定新目录。实际接数据库时只需改本地 `read_registry` 函数，凭据留在自己的环境。

```python
from pathlib import Path
from engine.report.strategy_report import load_source, render

def read_registry():
    return [{"strategy_id": "OWN-A", "strategy_name": "本地规则 A"}]

manifest = {"schema": "strategy-report-v1", "version": "own-1", "registry": "my.json"}
source = load_source(Path("."), manifest, tables={"my.json": read_registry()})
html, csv_bytes, md_bytes = render([], source)
out = Path("runs/strategy-python")
out.mkdir(parents=True, exist_ok=False)
(out / "dashboard.html").write_text(html, encoding="utf-8")
(out / "策略库汇总总表.csv").write_bytes(csv_bytes)
(out / "策略库汇总总表.md").write_bytes(md_bytes)
```

`tables` 的键逐一对应清单相对文件名。JSON 输入用对象或数组，CSV 输入用以列名为键的行字典列表。启用 `tables` 时所有声明的输入都从内存提供，不回退读盘。文件输入以原始字节计算 SHA-256，内存输入以键排序、无额外空格的 UTF-8 JSON 计算摘要。渲染阶段只用快照和随包 HTML 模板。
