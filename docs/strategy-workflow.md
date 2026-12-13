# 策略研究工作流

[保护目标与人工复核](research-controls.md)介绍目标登记、模型比较、离场和仓位对照。review 增加 --queue 目录选项，user_review 不覆盖原始评级。

策略端独立运行。你可以直接提供费后日收益，也可以从研究卡开始，逐步核验纸面抽检、账户结果、候选独立性及样本外证据。程序使用本地文件，研究者负责提出假设、锁定时间窗、出具账户证据和批准揭晓。

| 手上的材料 | 从哪里开始 | 可核对的结果 |
| --- | --- | --- |
| 先看一份完整样例 | `python -m engine.strategies demo` | 固定种子的合成批次、阶段结果、成交与未成交明细 |
| 已有候选收益、角色和基准日收益 | `python -m engine.strategy_eval run` | Dev 诊断、完整日期、重复路径、留出结果与 DSR |
| 已有信号或目标权重，需要先得到日收益 | [日线回放](strategy-replay.md) | 模拟账户、回放回执及可导入个人库的记录 |
| 准备新研究、已有冻结卡或已完成账户复核 | `init`、`register`、`screen`、`dev`、`seal`、`review` | 复算开发筛选和研究资格，列出全部阻断原因 |

从仓库根目录执行，下文使用 Python 3.11+ 和 [基础依赖](../requirements.txt)。每次演练、初始化和单独诊断请选一个新输出目录。批次内的 `--out` 指向新 JSON 文件。已有文件会保留。

## 先核对可重复的演练

```sh
python -m engine.strategies demo --out runs/strategy-study
python -m engine.strategy_eval run --version v9.3 --trials runs/strategy-study/trial_returns.parquet --roles runs/strategy-study/roles.json --selected Demo --benchmark runs/strategy-study/benchmark.csv --benchmark-name Synthetic_H00852 --out runs/strategy-diagnostic
```

演练生成一只虚构股票和一条虚构的基准曲线，日期使用工作日。`Demo` 经通用日线账户按固定权重回放，`Cash` 是基线，`Peer` 是独立性比对对象。样例沿用真实输入的 `H00852` 列名，数值全部合成。查看以下文件可从账本追到结论。

| 文件 | 预期看到什么 |
| --- | --- |
| `screen.json` | 近阈值层抽到 `Demo`，远阈值层抽到 `Unsimulated`。后者尚无账户，不能当作已验证失败 |
| `dev.json` | `sampled_missed=1`，`not_simulated=1`，`ready_ids=["Demo"]`。90 个开发日分成 12 块，924 次互补留出，单一路径的 `pbo=null` |
| `daily.csv`、`orders.csv`、`unfilled.csv` | 逐日现金与持仓估值、成交、拒单或未成交原因。空表保留表头 |
| `seal.json` | 开发证据摘要及逐项 SHA-256。命令另打印这份文件自身的 `seal_sha256` |
| `review.json` | 连续 Test 共 95 日。即使合成统计等级为 E3，单只股票剔除后也没有可复核组合。演练用标有 `synthetic_placeholder` 的保守 F1 占位，唯一阻断为 `F1`，状态 `watch`，另列 `user_review.status=pending_user_review`，不会写库 |
| `runs/strategy-diagnostic/report.json` | 对照 `dev.json` 中的 `overfitting_audit`，两者的 `path_map`、`N_eff`、`pbo_cscv`、`F2`、`plateau` 应相同。该命令仅诊断 Dev |

## 有费后日收益时直接诊断

```sh
python -m engine.strategy_eval run --version v9.3 --trials inputs/trials.csv --roles inputs/roles.json --selected Candidate --benchmark inputs/benchmark.csv --benchmark-name H00852 --out runs/my-diagnostic
```

- `trials.csv` 为宽表，如 `date,Candidate,Base`。每列是一条同一窗口、同一资金和费用口径的账户日净收益。`0.01` 代表 1%。日期使用严格升序、无重复的 `YYYY-MM-DD`，禁止补零、丢日或在命令里截短两张表求交集。
- `roles.json` 使用 `{"Candidate":"candidate","Base":"baseline"}`。角色逐列对应。`diagnostic` 可记录压力试验。仅 `candidate` 参加选优。`--selected` 指事前选定的候选，便于核查该列的 DSR。Parquet 自带一致的 `roles` 属性时可省略角色文件。
- `benchmark.csv` 只含 `date,benchmark_return`，提供同窗的逐日基准收益。可用自备指数并明确传入 `--benchmark-name`。这类诊断不会生成研究准入结果。完整工作流采用 [v9.3 规程](../specs/strategy-research.md) 的 H00852 点位与日期，其他基准须保留本名，不能改列名冒充 H00852。
- 两张收益表均可直接换为 Parquet，列名和单位相同。`date` 可放在同名索引。`--blocks` 取 `12` 或 `16`，每块至少 5 日。示例的 `benchmark.csv` 是日收益，后文的 `dev_levels.csv` 是收盘点位。

v9.3 按试验列顺序保留每条完全相同的候选收益路径的第一列，原列映射见 `path_map`。使用全部开发日，先按选段的超额 IR 选出赢家，再对同一名赢家统计互补段日均超额非正与日均绝对收益非正的频率。前者达到 30% 才触发 F2，后者单列披露。只剩一条路径时仍计算两种频率，`pbo_unavailable_reason=single_unique_path`。有多条路径时，PBO 达到 50% 且 F2 未触发会进入高原检查。有效试验数 `N_eff` 由去重后超额收益相关矩阵计算。

单独诊断的 `information_ratio_diagnostic` 给出年化日均超额、年化跟踪误差与两者之比。跟踪误差退化时比率为空。IR 用于选段排序和诊断。同窗账户判胜的主指标只允许 `annual_excess`、`sharpe` 或 `cdar`。Dev 的 `dsr` 与复核时合并样本外证据的 `DSR_U` 分窗报告。

[旧版 v9.2](../specs/strategy-v92.md) 可用 `python -m engine.strategy_eval demo --out runs/legacy-study` 查看。复算旧账本时给 `run` 加 `--version v9.2`，去掉两个基准参数。未指定版本且未提供基准时也走旧口径，报告会写 `statistics_version`。旧版使用至少两条候选的原始收益并截去开头不足整块的天数。`--oos` 和 `--checks` 配对使用，仅供旧版复核。旧版同窗比较中名为 `information_ratio` 的字段按年化收益差复算，保留用于核对历史记录。

## 新研究从空模板开始

```sh
python -m engine.strategies init --out runs/my-study
```

[13 份模板](../examples/strategy_research/) 中有 6 份 JSON 和 7 份 CSV。`init` 只复制填写样式，尚未产生审批、账户、封存或研究资格。用自己选择的研究编号和数据填写。程序不会读取作者的数据库，也不需要因子端输出。

| 模板 | 谁填写及何时使用 |
| --- | --- |
| `initial_card.json` | 决策者事前确定假设、机制、预测、停止条件、主指标、各臂角色、切分、历史适用性和前向日期 |
| `plan.json` | 登记参与者、目标队列、优先级、预算、抽样参数、独立性分类及封存清单 |
| `paper.json` | 按原始顺序列出纸面方案、角色、候选纸面 IR 及可选的完整结构指纹 |
| `dev_levels.csv` | 基准适配器提供 `date,H00852`，第二列为正的收盘点位。保留 Train 末日、隔离期与整个 Dev，截止 Dev 末日 |
| `accounts.json` | 账户核验者按 `id` 提供 `mechanism_pass` 和 `increment_pass`。未知留 `null` |
| `final_fields.json` | 提名后补齐这份字段表，与初始卡合并为新文件 `research_card.json`。程序读取合并后的文件 |
| `checks.json` | 经批准后写入按原顺序核对的预测、外部 Full 极值校准及可选历史复放汇总 |
| `timing_audit.csv`、`test_usage.csv` | 分别记录各来源读取、拟合、打分与隔离窗口行数，以及 Test 使用历史、授权和来源 |
| `research_results.csv`、`decision_log.csv` | 人工维护全方案结果、执行决定、理由及证据位置 |
| `research_map.csv`、`failure_registry.csv` | 人工维护分类、扩展维度、失败原因及再次尝试条件 |

最后三行的六张 CSV 是核查记录。CLI 不会替使用者填写这些记录或验证签字。真实数据的来源、时点、交易日完整性、账户对账和审批材料仍须外部核实。

### 1. 登记与纸面抽检

在 `plan.json` 的 `participants` 填写 `decision_maker`、`executor`、`reviewer` 和 `decision_id`。这些字段随卡片留痕。登记人员负责保留对应的实际决定及权限凭证。

`initial_card.json` 至少列三条不同的 `predictions`，用从 0 起算的 `non_return_prediction` 指明一条非收益预测。填入失败预演、预期效应和停止条件。`arms` 的顺序必须与将来的日账列序一致。`split` 中的 `train`、`dev`、`embargo`、`test` 为首尾均包含的日期对。Train 与 Dev 之间、Dev 与 Test 之间各留至少 `horizon_days` 个交易日。`reference=null` 时主指标用 `annual_excess`。若有同窗比较，事先指定 `reference` 及主指标。高原回退候选 `fallback_candidate` 也需事前指定。

`plan.json` 中 `priority` 恰好列出所有候选，`budget` 表示最多定案人数。`queue=new` 填 `active`、`min_days` 和 `taxonomy`。确实没有现役对象时填写空数组。`replacement` 和 `portfolio` 要明确 `target`。`artifacts` 四类路径均相对本批目录，分别登记代码、输入、参数与信号文件。每类至少列一项，只放开发阶段可接触的材料。

```sh
python -m engine.strategies register --batch runs/my-study
python -m engine.strategies screen --batch runs/my-study --out runs/my-study/screen.json
```

`register` 新建 `registration.json`，请在批次外保存命令打印的 `registration_sha256` 和决定记录。下一步填好 `paper.json` 后再运行 `screen`。按 `policy.pass_min` 和 `near_min` 两个包含等号的下界分层。通过层全部复核，临界层和远端层按同一事前种子、各自预算独立抽取。`structure_sha256` 只用于上游已核实结构相同的方案。保留 `screen.json` 后，`dev` 会复算抽样安排并比对。

### 2. 对接真实账户结果

使用者须自行生成真实费后账本。`dev` 不负责训练模型、生成信号、运行专用竞价模拟或从纸面收益推断成交。使用同一规则、基准和资金配置的日净值下界计算日收益，首个收益保留前一日净值或账户起始资金锚点。

| 新增文件 | 日期和字段 |
| --- | --- |
| `trial_returns.parquet` | Dev 一日一行，`date` 后按 `arms` 顺序放完整试验列，保存小数日收益。前后不得混入预热、隔离、Test 或历史日 |
| `active_returns.parquet` | `new` 队列存在现役策略时，按同一日期提供各现役列的账户日净收益。现役缺列、少日或证据不足会列为待核 |
| `artifacts` 指向的文件 | 上游实际采用的开发代码、输入快照、参数和信号。请自行保存可核对的完整版本 |

已有 CSV 时，在本批目录将同字段的宽表转成 Parquet。以下代码保留列序、日期文本和原始浮点精度。现役表和后文样本外表按同样方式转换，样本外表还要保留文本列 `window`。

```python
from pathlib import Path
import pandas as pd

source = Path("trial_returns.csv")
target = source.with_suffix(".parquet")
frame = pd.read_csv(source, dtype=str, encoding="utf-8-sig")
for column in frame.columns:
    if column not in ("date", "window"):
        frame[column] = frame[column].astype(float)
with target.open("xb") as output:
    frame.to_parquet(output, index=False)
```

```sh
python -m engine.strategies dev --batch runs/my-study --out runs/my-study/dev.json
```

1. D1 由逐日费后账户复算年化超额。若同时提交 `net_excess`，须与复算一致。收益路线须有正净超额。防守与组合按同窗保护证据判定。各路线须确认机制与增量。未模拟、已模拟待核、失败和抽样漏选分开统计。
2. D2 对所有正式候选复算相对留出检验。收益路线遇 F2 停止，保护路线保留收益诊断。收益路线出现高原只保留事前指定且实测通过的回退候选。
3. D3 按冻结优先序，将新增候选与现役对象和已选代表逐一比较。基础标签为 `universe_domain`、`signal_paradigm`、`holding_horizon`、`position_regime`。可增列 objective、entry_clock、exit_rule、risk_overlay、allocation、model_family，双方都有的字段才比较。扣除目标与模型名，差异至少两维，且前三维至少有一维不同。使用未舍入的有符号超额相关，超过 0.60 会冲突。原始相关、残差相关和 beta 差另列。替换与组合队列按登记预算分流，`selection=null`。

`dev` 先检查 Parquet 日期列，再解码开发账户收益。基准读取器在获准末日停止。录入方负责核对完整市场交易日历，程序只能比较已提供的日期。若 `ready_ids` 为空，请检查 `blockers`、`pairing` 和 `selection.pairs`，保留本批失败记录。

### 3. 封存并在批准后复核

将 `final_fields.json` 的已填字段和原始 `initial_card.json` 合成 `research_card.json`。`nominee` 必须在 `ready_ids` 中，`test_candidates` 列出可定案的全部 Test 候选。`design_cutoff` 从 Dev 末日至 Test 前一日。将与当前 Test 有重叠的既往记录逐项写入 `prior_tests`，每项填 `id,start,end,count`。`N_test_prior` 为这些次数之和，`test_use` 为记录条数加一。首次使用填写 `[]`、`0`、`1`。

```sh
python -m engine.strategies seal --batch runs/my-study
```

`seal` 重新执行开发复核，对研究卡、登记回执、计划、开发结果和清单文件逐项取指纹。`dev_levels.csv` 必须已经裁到 Dev 末日，避免封存时读取后续字节。在批次外另存打印的 `seal_sha256` 和 `research_card_sha256`。该指纹用于完整性核验，实际揭晓需要另行批准。

批准后再由外部账户和审核者提供以下材料。

| 文件 | 必须核对的内容 |
| --- | --- |
| `review_levels.csv` | 表头 `date,H00852`，沿用已冻结的开发前缀，延长至获准复核的末日。连续 Test 和前向窗口都要有前日锚 |
| `oos_excess.parquet` | 一日一行，`date,window,net_return,benchmark_return,excess,unquoted_ratio`。`window` 必有连续 `test`，可有 `history`。`excess` 等于费后下界收益减基准收益，未报价占比按 0 至 1 的小数表示。若预登记同窗比较，每个其他臂再提供 `arm__列名` 的账户日收益 |
| `checks.json` | `prediction_checks` 逐项为真、假或空。`extreme_full.core` 必须含 `stock_best_1pct` 与 `day_best_1pct` 的外部校准结果，各有 `grade` 和未舍入的 `adjusted_annual_excess`。任何一项非正即触发 `extreme_full.F1`。真实复核不能沿用演练占位 |
| 可选账户分析 JSON | `--account-analysis` 可合并 `provenance`、`leakage_audit`、`delisted_audit`、`interval_analytics`、`stock_pnl_extremes`、`robustness_diagnostics`、`deploy_labels` 和 `overfitting_audit.execution_lag_sensitivity`。旧评级、冲突字段和不一致的 Full 极值结果会被拒绝 |

历史适用性在初始卡登记。`history_policy=unavailable` 要填写 `history_reason`。`independent` 或 `diagnostic` 均须预登记 2016–2020 范围内的 `history_dates` 和 `history_n_returns`，随后提交历史逐日记录及 `checks.history` 的 `window_start,window_end,n_returns,unquoted_peak_ratio`。仅独立且未报价峰值不超过 5% 的历史段纳入合并窗口 U。查看 `evidence.history_state` 和 `t_history`，缺历史时不能把 `F3=false` 解读为已通过跨期检验。

将下方 `SAVED_SHA256` 替换为此前另存的封存回执指纹。

```sh
python -m engine.strategies review --batch runs/my-study --seal-sha256 SAVED_SHA256 --out runs/my-study/review.json
```

`review` 核对冻结材料，再读取获准的样本外结果。U 按段分别中心化计算 HAC，不跨段计算滞后积。DSR 使用 `max(N_test,N_eff)`。`admission_review` 同时给出 `first_blocker` 和 `blockers`。研究资格 `research_eligibility` 可能为 `closed`、`watch` 或 `eligible_for_review`。`research_authorization=false`、`registry_written=false` 表明程序没有签发或代办登记。`independent_count` 留空，`capital_applicability` 只展示已提供的账户适用性标签。[个人库](personal-libraries.md) 有独立的登记入口，复核 JSON 与个人记录格式不同。

### 4. 分期前向复核

在初始卡把 `forward_start` 和严格递增的 `forward_checks` 写好。每个检查日只新增一个 `forward_YYYY-MM-DD.parquet`，列与样本外表一致，`window` 全部为 `forward`，只包含上一次复核后的新增交易日，末日恰为当期检查日。保留原始 Test 和此前各期文件，按获准日期延长 `review_levels.csv`。

```sh
python -m engine.strategies review --batch runs/my-study --seal-sha256 SAVED_SHA256 --forward-end 2027-01-29 --out runs/my-study/review_2027-01-29.json
```

示意日期要换成已登记、实际到期并获准的日期。程序累计读取截至该日的所有分期文件。每次事前检查按全部 `test_candidates` 再计一次，缺少前期、重复日、缺基准或临时新增检查日均不能复算。实际到期、权限、Test 既往使用的完整性以及封存后陆续产生的原始证据，需由使用者另行留存核验。

## 复核失败时

- `participants` 缺项会阻止登记。若已登记后更改 `plan.json`，后续命令会报告与登记不符。保留原批，新版本使用新目录。
- 修改已封存信号或研究卡，会在读取样本外底表前停止。检查原始材料和外部回执，避免用新哈希替代先前承诺。
- 有效的 `watch` 或空 `ready_ids` 是研究结果，命令仍可正常退出。输入格式、文件、日期、指纹等错误返回退出码 2。具体正反例见 [工作流测试](../tests/test_strategy_workflow.py) 和 [统计复算测试](../tests/test_strategy_statistics_v93.py)。

进一步核查可参阅 [阶段实现](../engine/strategies/workflow.py)、[准入决策表](../specs/strategy-admission.md)、[统计方法](../specs/strategy-methods.md) 与 [证据附录](../specs/strategy-evidence.md)。
