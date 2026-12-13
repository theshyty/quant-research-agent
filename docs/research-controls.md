# 研究前先确定哪些问题可以改变结论

[首页](../README.md) · [因子操作](factor-workflow.md) · [策略操作](strategy-workflow.md) · [可运行示例](../examples/research_extensions.py)

两端各自启动，使用者保管数据和审批记录。下面三个例子都用合成输入。前两个只需基础依赖，最后一个另需 PyTorch。请从仓库根目录执行。

## 1　财报和估值分开取

```sh
python -m examples.research_extensions clocks
```

[align_fundamentals](../engine/data/fundamentals.py) 接收已裁好的交易日列表、字符串证券列表和至少一张表，返回按字段组织的日期 × 证券面板。输入须提供完整市场日历，包含已授权的预热行，不能只取个股有报价的日期。调用方负责原始数据版本、公告实际送达时间、盘前截止规则和历史证券身份。

| 输入表 | 主键及可用列 | 可知时点 |
| --- | --- | --- |
| reports | effective_date、sid 及 从 REPORT 的 13 项中选取的字段 | effective_date 是该版本首次允许盘前取用的交易日。盘后才披露的报告不能填当天。新版本覆盖整行，缺失留空 |
| valuations | date、sid 及 从 CLOSE 的 7 项中选取的字段 | after_close 使用当日行，preopen 按市场日历整体滞后一行。首日和上日无估值时留空 |

示例中周一盘前已能看到当日生效的 ROE 和上周五的市盈率。周一缺少估值，周二盘前市盈率为空。该函数只做已知数据对齐，不下载财报，也不证明时点真实。若有效版本早于起始日，先准备经验证的起点快照并保留原生效记录。

## 2　回看、预测、调仓和持仓分开记

[信息窗口](../engine/factors/signals/periods.py)以最长单个窗口分类，1–5 日短线，6–10 日偏短线，11–60 日中线，超过 60 日长线。同比和滚动十二个月单列。不清楚的自定义计算、缺少父项的公式先留待核。提供完整血缘的目录可用 classify(rows) 递归检查。实际预热可能比最长单窗长。

- 在 split.json 登记 horizons 的非空子集，可选 1、3、5、10、20、40、60、120。未填时沿用前五项，隔离至少取最大 H。每份分数表只评价候选事前指定的 primary_horizon。短期预测不会改变公式的信息窗口。
- structure 的 --reference 读取含 factors 数组的对象。已筛选的参考集可直接提供。提供整份同期快照时加 --active-only，按 lifecycle_status、factor_category、value_scope 取在役同类，排除被阻断者。不要用今天的成员倒推历史快照。无有效参考集不能声称完成去重。
- 解析树完全重复会停止。结构相似度达到 0.80 标记 requires_incremental_comparison，列出最近邻。相同体系、拥挤方向均可立项，后续用相同预算、日期、成本和可交易样本，对比原池、增配及替换。重叠和风格暴露另报。
- 在 [select_pool](../engine/report/factor_usage.py) 中指定 information_period 可限定信息档。默认只取在役的合格用途成员，数量由实际结果决定。查看旧档时保留当时的状态、决定和诊断峰值。

## 3　预先选定一条快筛路线

沿用 [screen 命令](factor-workflow.md)。在 split.json 中登记以下三种 screen_policy 中的一种。先冻结研究问题，再提供已截到开发末日的分数表。以下数值用于演示，不能跑完三条挑最好的一条。

```json
{"route":"stable","fraction":0.1,"min_days":40}
```

稳定路线在开发段检查有效入选日数、平均 Rank IC 和入选组合相对基准的平均收益，后两项须为正。fraction 是入选比例，G10 是十分组中的高分组，H10 是十日预测。groups 参数仍控制分组诊断。

```json
{"route":"recent","fraction":0.2,"recent_days":60,"min_days":20}
```

近期路线取最后 60 个成熟信号日和此前所有成熟日。各段须至少有 20 日同时可算 IC 和入选超额。近期 IC 为正、较早期提高且近期超额为正才建议专项精验。

```json
{"route":"event","event_threshold":2.0,"min_events":6,"min_win_rate":0.6}
```

事件路线按方向对齐后的得分触发，不按比例选股。从首个触发日起至少相隔 H 个交易日再计下一次。没有信号的月份不计失败。默认最少 6 次，参数下限 3 次。可观察事件不足或任一计入事件缺完整组均收益时留观察。均值须为正且胜率达标。错开观察窗口不保证经济独立性。

三条路线都需为每行添加同日一致的 benchmark_return，单位为与 label 同期的基准收益小数，成熟日不可空。先确定入选者，再按可观察标签求等权均值。核对 selected_count 和 labeled_count，部分缺失会影响可比性。各段末尾 H+1 个信号日不计绩效。风险、拥挤和状态用途保留诊断，另交专项证据。原有 rank_ic minimum 简单演练仍可运行。所有结果只是开发诊断，不替代费用、正交、锁定测试与批准。

## 4　复核防守策略和组合增量

```sh
python -m examples.research_extensions variants
```

[Variant 与 run_variants](../engine/strategies/execution/variants.py) 复用统一日线模拟账户。示例保留底仓、止损、动态保护和固定仓位四组。固定仓位 70% 是演示参数，不保证等暴露。正式择时研究还需同一底仓、动态规则和等暴露静态对照，事后匹配的暴露仅供解释。

- 调仓用 rebalance 设定间隔，exit_rank 给已持股留名次缓冲。max_hold、stop_loss、take_profit、trailing、trend_days 控制期限、止损、止盈、从高点回落和趋势退出。启用趋势时也过滤新入场。复权价格变化以首次进入的执行时钟价格为参考，未模拟盘中路径。
- gross 给出总目标，vol_target 依据基准波动缩放，market_drawdown 和 reduced_weight 定义回撤触发与缩仓倍数，inverse_vol 按历史波动倒数分配。观察不足时可能持有现金。每次独立传入同一组价格、证券轴、基准和初始条件。
- decision_trace 是目标及待执行退出原因，orders_df 与 unfilled_df 分别记录成交和受阻。post_exit_10d 从实际清仓日的复权收盘计算到第十个交易日，尾部不足或端点缺价留空。这一结果不能参与此前决策。

在 initial_card.json 中保留默认收益目标，或在登记前填写下列字段，将 Ref 登记为 arms 中的 baseline。组合目标把 kind 改为 portfolio，提交加入前后独立记账的组合。最终卡保持同一目标。

```json
{
  "primary_metric":"cdar",
  "reference":"Ref",
  "objective":{"kind":"defense","min_drawdown_gain":0.015,"max_annual_cost":0.01,"min_down_days":20}
}
```

[保护目标复算](../engine/strategies/admission/objectives.py)使用开发日表中的 Ref 与候选，以及各验证窗内的 arm__Ref 和 net_return，均为同日费后日收益。每窗单独从净值 1 起算。例中要求最大回撤改善至少 1.5 个百分点、最深 5% 日回撤均值降低、至少 20 个底仓下跌日、下跌日收益之和的比率低于 1、按 252 乘日均收益差计算的年化代价不超过 1 个百分点。底仓最差 5% 日的平均差额另报。始终保留相对 H00852 的收益等级和失败项。

## 5　固定模型组合

```sh
python -m examples.research_extensions models --out runs/fold-example
```

需本机另外安装与环境匹配的 PyTorch。输出目录必须全新且路径不得含上级跳转。示例为五种模型各训练一轮，重新加载各自的参数包、核对预测，并输出逐模型预测和等权 ensemble。实际使用 [compare](../engine/strategies/development/sequence_models.py) 可指定 names 子集及预先锁定的非负 weights。保留朴素基线和每次尝试。

linear、dlinear、transformer、patchtst、pathformer_lite 是日线标量回归的轻量实现，未复现论文完整实验。输入为样本 × 历史长度 × 特征数，标准化只用训练窗。train_label_end 须早于 dev_start。使用者负责逐行检查标签成熟、隔离、缺失处理和折内拟合，不能把 Test 传给开发比较。模型文件只留在使用者本机。

## 6　把有争议的证据留给人

```sh
python -m engine.factors admission --spec candidate-with-evidence.json --queue runs/factor-review
python -m engine.strategies review --batch runs/my-study --seal-sha256 SAVED_SHA256 --queue runs/strategy-review
```

以上使用自己的完整证据和另存的封存指纹。待审文件按内容摘要命名，重复提交相同材料复用同一份文件。缺硬证据、明确拒绝的因子及仅观察的策略不入队。

- 因子须逐项核对方向、可知时点、状态开关、必要样本和证据。软项按单项算，达到九成可送审。review、passed 和 standard_admission 分别记录复核资格、全项结果及正式条件。
- 收益目标无阻断或只有一个问题且该问题不属于 E0 或高原回退违规，可进入待审。防守或组合目标须在开发及每个适用验证窗达到保护条件。user_review 保留所有问题和封存指纹。原 admission_review 不改写。演练的 F1 仍存在，watch 和 pending_user_review 可同时出现。
- 由使用者核对原始账目、决定是否接受问题并保留理由。入队不更新正式库、不批准部署。合成演练只供核对接口。
