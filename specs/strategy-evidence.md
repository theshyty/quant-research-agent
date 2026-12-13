# 日线策略引擎 v9.3 证据附录

[保护目标材料](../docs/research-controls.md)随初始卡冻结 objective，另列 entry_clock、exit_rule、risk_overlay、allocation、model_family 等策略分类。以实际账户与对照日账复核，待审材料连同全部原始问题交使用者终审。

[主规程](strategy-research.md) · [准入决策表](strategy-admission.md) · [方法手册](strategy-methods.md)

本页说明交给谁、传什么、怎样复核。所有字段和数值均使用未舍入原值。研究记录以实际发生顺序保存，禁止覆盖旧版证据。示例只演示格式，不能用作实际交易日期或策略授权。

## A　开工与两次冻结

**开工前**确认数据源、版本、可用区间和交易日历。按[操作指南](../docs/strategy-workflow.md)填写自己的研究卡。登记前明确候选、参照、诊断的角色，按时钟核查可用字段。以下两条命令分别生成合成演练和空模板，使用不同的新目录。

```sh
python -m engine.strategies demo --out runs/strategy-study
python -m engine.strategies init --out runs/my-strategy-study
```

核对实际返回的日期、基准完整性与 `preflight_passed`。这只检验市场基础覆盖，不能代替目标池的可成交性检查。分别记录读取、拟合、评分的最早最晚日期及行数。保存前缀一致性验证和预热长度检查的差异样本。

**开封前**允许按初始规则填定选中对象和实际成本，生成最终 `research_card.json`。记录初始卡、变更时间、原因、是否已见开发结果及两次哈希。改主判据、候选资格、回退顺序或评价区间须新开登记。正式卡的原始字节 SHA-256 进入 `spec.research_card_sha256`。分析、规格和研究卡的 `admission_version` 均为 `v9.3`。

| 文件或字段 | 约定 |
| --- | --- |
| `hypothesis / mechanism / predictions` | 假设、机制文本和预测文本列表。无机制用空字符串。每条预测另留可观测阈值、窗口、数据源和结果证据。用 `non_return_prediction` 指明一条非收益预测的从零起下标 |
| `kill_criteria / premortem / expected_effect / seed` | 停止条件、失败预演和排查办法、预期量级及依据、非负整数种子。记录费用口径、研究预算、纸面分层与抽样方案 |
| `split / horizon_days / design_cutoff` | `train, dev, embargo, test` 各为含首尾的 ISO 日期对。以交易日计的最大隔离需求。设计实际使用行情的最晚日期，至少覆盖 Dev 末日。另存设计冻结时间和数据可得性凭据 |
| `arms / blocks` | 有序对象的键为试验列名，值为决策表 D1 的角色。按相同列序写入 Parquet，禁止序列化时重排。分块数在开工前锁定 |
| `fallback_candidate / nominee` | 前者开工时指定，未设置填 null。后者在开封前锁定，等于 `spec.internal_code`。每份申报只提名一条 |
| `test_candidates / reference / primary_metric` | 本组全部参与定案的候选名列表。纯基线不占次数，参照名用 `reference`。无挑战对照填 null。主判据只能是 `annual_excess`、`sharpe` 或 `cdar` |
| `prior_tests / N_test_prior / test_use` | 历次重叠使用的对象列表，每项含唯一 `id`、起止 `start,end`、正整数 `count`。每组保留关联的原始登记与授权。次数合计填第二项，使用记录条数加一填第三项。无既往使用时分别为 []、0、1 |
| `history_policy` | 未见且可复放填 `independent`，已参与设计填 `diagnostic`，两者须登记 `history_dates`（首末收益日）与 `history_n_returns`（日历笔数）。缺依赖字段填 `unavailable` 和 `history_reason`，不得看到回放结果后改填 |
| `forward_start / forward_checks` | 前向起点与严格递增的正式复核日列表。暂不做前向复核填空列表。首次检查即使用起点至检查日的全部交易日，此后只追加 |
| `strategy_taxonomy` | 基础四维字段为 `universe_domain`、`signal_paradigm`、`holding_horizon`、`position_regime`。记录具体差异，不以标签改名构造独立性 |

## B　逐日底表和复算

所有文件放入本次 `--batch` 指定的独立目录。表以 `YYYY-MM-DD` 为索引，或用唯一的 `date` 列。日收益 1% 写为 0.01，净值和收益禁止混传。

| 输入 | 必备内容 |
| --- | --- |
| `trial_returns.parquet` | 仅 Dev。逐日每列一条费后账户日收益，列序和角色与研究卡一致。首日按真实前日锚或新账户初始本金。纯基线、诊断、失败尝试及无法完成的原因均保留 |
| 冻结 H00852 | 传入一列未归一化的收盘水平，覆盖训练末日至最后核准估值日。用日历核验两处隔离和完整收益区间。开发调用只接触 Dev 及以前的数据 |
| `oos_excess.parquet` | 仅原始连续 Test 和适用的历史段，封存后不改写。列为 `window`（history、test、forward）、`net_return`（S1 下界）、`benchmark_return`（H00852）、`excess`（两者之差）、`unquoted_ratio`（未报价暂估市值 / 上界权益）。即使历史只诊断也交完整日表 |
| `forward_YYYY-MM-DD.parquet` | 每个预定复核日一份增量，仅含上次检查后新出现的交易日，首期从登记的前向起点开始。字段同上，`window` 为 forward。调用复算函数前按日期拼接原表及截至当期的全部增量。 |
| 配对列 | 提交同一张表中的 `arm__方案名`，含纯基线或可选底仓和其他全部参评者的账户费后日收益。被提名者直接用 `net_return`。若无挑战对照，其他受测者保留各自的试验记录 |
| `overfitting_audit` | 保存正式开发复算全部返回值，再合并 `extreme_exclusion.Full`、`execution_lag_sensitivity.excess_retention` 及适用的 `historical_oos_2016_2020`。后者包含 `window_start, window_end, n_returns, unquoted_peak_ratio, cagr_lower, max_drawdown_lower` |
| `leakage_audit` | `embargo_rows, test_rows, history_rows` 记录开发期后段解码数。另报 `warmup_fit_rows, warmup_score_rows`。可用预热读取量单独报告 |
| `analytics` 其余项 | `prediction_checks` 按卡顺序写 true、false 或 null。成交重建、退市与突转 ST、收益区间、个股极值、年度及五维表、延迟诊断和部署标签按方法手册生成。保留数据源与逐笔对账差异 |

### 三个入口的边界

[六阶段命令与模板](../docs/strategy-workflow.md)记录一组候选从开发到封存及证据复核的过程。以下分清三种输入。

1. **开发**用 [trial_audit_v93](../engine/strategy_lib/statistics.py) 输入试验表、角色、同窗 H00852 **日收益**与分块数。核对 `path_map`、`n_candidates`、`N_eff`、`pbo_cscv.n_trials` 和 `selection_counts`。其中 `prob_oos_loss` 指相对非正，`prob_absolute_loss` 指同赢家的绝对非正。旧 `trial_audit`、旧 `pbo_cscv` 命令和独立 `strategy_eval` 示例只用于旧口径或诊断，不可作为新版凭证。
2. **开封后**调用 [assess_v93](../engine/strategies/admission/strategy_admission.py)，依次传最终登记卡、提名列名、试验表、H00852 **收盘水平**、样本外底表。关键字传 `prediction_checks`、`extreme_full` 和适用的 `history`。返回 `admission_version, prediction_checks, overfitting_audit, evidence, red_flags, admission_review`。保留原账户分析和极值等资料，按字段合并。禁止用手填等级替代复算。失败条目留存响应和原始输入。
3. **正式登记**由使用者另行核实原始账户、分析结果、模型及曲线。连续 Test 的起算锚点是前一交易日。下界和基准分别连乘后再计算复合年化差。个人库登记与正式准入独立。

[合成演练源码](../engine/strategies/demo.py)从零生成底表，故意保留一项触发 F1 的样例，方便核查阻断原因。

## C　登记操作与保护

- 在研究目录另存登记、封存和复核输出。按 [review 的参数](../docs/strategy-workflow.md)核对外部保存的封存指纹、已批准的前向日期和累计复核次数。
- 按[模型包说明](../docs/README.md#model)核实各折参数和清单。核实完整成交、极值复核、小账户和容量结果，分别注明缺失证据。
- 在[个人策略库](../docs/personal-libraries.md)登记结果，或[用自己的档案和曲线出报表](../docs/strategy-reports.md)。正式登记应由用户另行执行，不能从演练档案推断已通过。

## D　哪些证据必须由研究者复核

程序可重算输入表间的对应关系。它无法仅凭登记者填写的布尔值证明所有历史打开记录都已申报，也无法独立推断机制解释、时点真实性、预测内容与订单来源。核对封存时间、原始数据指纹、首次使用台账、权限日志、全市场交易日历、跨批重叠记录、模型训练终点和逐笔复盘。归档前用独立实现抽查关键数值。出现矛盾先停在待核验状态。

## E　外部方法如何使用

| 一手来源 | 采用的具体做法 | 本地证据和限制 |
| --- | --- | --- |
| [RD-Agent 去重](https://github.com/microsoft/RD-Agent/blob/main/rdagent/scenarios/qlib/developer/factor_runner.py#L40-L55) | 先查新旧特征的逐日截面相关，减少同源重复 | 保存覆盖率与配对路径。特征阈值不套到策略日收益 |
| [AlphaGen 组合研究](https://arxiv.org/abs/2306.12964) | 对可能互补的信号做加入前后配对 | 成本、暴露和替代项可比，只计整套组合 |
| [Qlib 滚动任务](https://github.com/microsoft/qlib/blob/main/qlib/workflow/task/gen.py#L142-L180) | 滚动训练与标签截断单独登记 | 逐折保留标签成熟日、预测起点和可用时钟 |
| [Freqtrade 前视检查](https://www.freqtrade.io/en/stable/lookahead-analysis/)和[递归检查](https://www.freqtrade.io/en/stable/recursive-analysis/) | 检查截断与预热长度改变后输出是否变化 | 比较进入订单的信号，不移植其市场成交模型 |
| [RQAlpha 撮合器](https://github.com/ricequant/rqalpha/blob/master/rqalpha/mod/rqalpha_mod_sys_simulation/matcher/bar_matcher.py#L49-L70) | 把竞价时钟、价格与成交量来源单列 | 对账每笔委托与回退条件，保留本项目容量约束 |
| [skfolio 时间前推](https://skfolio.org/generated/skfolio.model_selection.WalkForward.html)和[组合净化切分](https://skfolio.org/generated/skfolio.model_selection.CombinatorialPurgedCV.html) | 把时间可部署性和选优风险分开 | CSCV 无法替代前向，净化交叉验证也不等同于 CSCV |

统计方法见 [PBO 与 CSCV 原文](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)及[折减夏普原文](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf)。本版的留出失效率、门槛和试验数会计均为项目约定。这些门槛属于本研究规程，实际误拒率与误纳率须在用户数据上另行校准。
