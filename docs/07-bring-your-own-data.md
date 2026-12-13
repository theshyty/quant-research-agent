# 07 · 使用自己的数据

[财报与收盘估值的两种使用时钟](research-controls.md)使用预截交易日历，分别处理生效版本和上一市场交易日估值。

作者的数据库、数据指纹、证券轴和访问凭证不随仓库发布。数据访问在原研究工程中分布于中心加载器和各批次，公开版列出接入点，并保留一个明确格式的参考适配器；没有新增通用数据库服务。

**先判断需不需要配置行情。** 已有长表、日收益或冻结预测包时，分别按[因子入口](README.md#factor)、[策略入口](README.md#strategy)或[交接工具](../specs/research-handoff.md#exchange)运行即可。以下配置供希望直接调用底层行情和账户组件的使用者参考。

## 各系统内的面板约定

两套系统各自准备数据并锁定数据版本，不要求连接同一数据库或共用运行目录。这里描述可复用组件接受的格式，不代表两端必须统一启动或共同读取。选择跨系统对接时，再核对交接工件的日期、证券轴、字段语义和可知时点；详见 [对接协议](../specs/research-handoff.md)。

多数接口接收 `dict[str, pandas.DataFrame]`：键是字段名，行是按交易顺序排列的 ISO 日期字符串，列是证券标识。同一任务使用的字段必须拥有相同日期与证券轴。不要依赖静默排序或填充来掩盖缺失。

使用者负责统一复权口径、成交额与股数单位、交易状态、停复牌、上市退市和公司行动的含义。未知状态与未报价不能随意填成“可交易”或零收益。财务、公告和行业信息还必须记录当时可知时间。

## 接入点

| 文件 / 函数 | 读取或接受什么 | 返回或用途 |
| --- | --- | --- |
| [适配器](../engine/data/adapters/local_example.py) `read_manifest(view_dir=None)` | 调用者指定目录下的 `manifest.json` | 冻结清单对象 |
| 同上 `load_view(view_dir=None, fields=None, *, start=None, end=None)` | 数组列 Parquet、清单；分类字段需字典 | `(manifest, panel)` |
| 同上 `load_benchmark(code='H00852', dates=None, *, calendar=None)` | `data/benchmark.csv`，以 `date` 为索引，指数代码为列 | 按请求截止日读取并校验日历前缀，返回所选日期点位 |
| [值域处理](../engine/data/validation.py) `validated_score_inputs(panel)` | 调用者已经对齐的字段 | 对部分非法值掩码后的字段字典 |
| [标签](../engine/screen/labels.py) `fixed_h_valuation` / `execution_exit` | 复权开盘价、公司行动与执行状态 | 不同用途的收益标签及缺失原因 |
| [账户](../engine/account/simulator.py) `run_daily_backtest(panel, benchmark, decide_fn, config, ...)` | 同轴行情、状态、基准与目标权重回调 | 账户、订单及审计信息 |
| [账本审计](../engine/account/ledger.py) `reconstruct_positions(daily, orders, panel, initial_cash, ...)` | 每日账本、订单、行情，可选持仓 | 持仓重构与核对信息 |
| [诊断](../engine/overfit/diagnostics.py) `load_trial_returns(path)` | 使用者自己的 Parquet 试验收益矩阵 | 日期 × 变体收益矩阵 |
| [归档](../engine/archive/models.py) `verify_model_bundle(model_dir, ...)` | 使用者自己的参数包及清单 | 完整性和因果日期核对 |

原工程还存在历史 SQL 读取、前序批次缓存、封存数组与报告读取等入口；这些依赖作者研究状态的部分没有发布，不能通过改一个连接地址恢复全部批次。

## 参考适配器的文件格式

`stock_day.parquet` **每一行是一个交易日**。`date` 列存日期，其他字段是按清单证券轴排列的定长数组列。它不是通常的一行一个 `date × sid` 记录的长表。

| 清单字段 | 含义 |
| --- | --- |
| `dates` | 与 Parquet 行顺序一致的交易日期 |
| `assets` | 每个数组单元的证券顺序 |
| `fields` | 可读取的字段名 |
| `bytes`、`sha256` | `stock_day.parquet` 的大小与文件指纹 |
| `categorical_fields` | 需要字典解码的字段，可选 |
| `artifacts` | 分类字典等文件的大小与指纹；使用分类字段时需要 |

分类字段使用 `field_dictionary.json` 的 `dictionaries` 映射，分类码必须处在字典范围内。读取器检查请求日期、登记字段、文件指纹、实际日期和分类码；它不会替你生成可信的数据清单。

默认路径是 `data/view/`，可将 [配置样例](../configs/active_view.example.json) 另存为 `configs/active_view.json` 并填写自己的 `view_dir`。相对路径相对于进程工作目录解析，因此从仓库根启动，或填写自己的绝对路径。也可直接向 `load_view` 传 `Path`，避免依赖默认配置。数据目录由使用者创建，不包含在公开仓库中。

## 字段与轴的差异必须显式处理

| 调用场景 | 关键约定 |
| --- | --- |
| [因子定义案例](../examples/factor_batch/definition.py) | 需要 `traded`、`action_blocked`、`eligible`、`close`、`high`、`total_turnover`、`volume`、`turnover_rate`、`limit_up`、`limit_down`；限价字段必须是价格矩阵 |
| 账户撮合 | 使用未复权交易价格、成交额和状态；具体所需字段及可选公司行动字段以 [撮合](../engine/account/simulator.py) 和 [买入资格](../engine/account/guards.py) 为准 |
| 账户涨跌停 | 兼容显式 `limit_up_hit` / `limit_down_hit`、布尔状态或数值限价；不要把这种兼容性推广到因子案例 |
| 训练案例 | 因子数组为日期 × 证券 × 特征；可买掩码与目标为日期 × 证券；三个轴必须与 `dates` 一致 |
| 收益诊断 | 输入为收益率；基准加载器返回的是指数水平，不能未经转换直接当作收益 |

最后两个轴尤其容易被混用：公式计算一般以日期 × 证券为张量，相关性批计算还增加因子轴。应以具体函数签名和调用实现为准。

## 成交时点与初始资金

首次执行日必须有前一交易日供生成信号。基准水平序列也要覆盖这个起点。净值摘要以期初资金为锚，返回的 `nav_df` 仍从首个执行日开始。

1. 买入软门槛只使用信号日已知收盘价和历史成交额。成交日的 `eligible`、`traded` 和 `is_st` 需要在对应时钟已经可知，不可以用日终修订状态还原开盘。
2. 优先提供数值涨跌停价。使用布尔掩码时须匹配执行时钟。若日线无法证明当时可以成交，请先补齐数据或单独说明限制。
3. 按指定 `execution_clock` 检查成交价格和限制。缺少指定价格时保留未成交原因，不能用其他时点的价格替代。无历史容量、限价缺失、强制退出受阻时，结合订单记录和剩余持仓核对。
4. 在 `st_buy_check` 中同时核查 `st_buy_count` 与 `unverified_buy_count`。任何一个非零都无法通过。账本重建另按可卖股数检查当日回转。

## 从撮合到独立账本核对

[撮合器](../engine/account/simulator.py) 的订单行给出了合计费用 `fee`、佣金 `commission` 和交易原因 `reason`。[账本重建](../engine/account/ledger.py) 另需订单优先级 `priority` 和六项费用明细，分别为佣金 `commission`、印花税 `stamp_duty`、过户费 `transfer_fee`、滑点 `slippage`、冲击 `impact` 和 `p3_penalty`。两者的输出和输入无法直接相接。

接入时应以原始成交记录为依据，保存信号日、成交日、方向、数量、成交价、成交金额、优先级和费用分解，并逐日核对现金、持仓与估值。仅有合计费用时，应标明分项证据缺失。用零填满未记录的分项会破坏独立复核的意义。

## 日期限制的证据边界

基准 CSV 与行情 Parquet 的读取方式不同。调用 `load_benchmark(dates=..., calendar=...)` 时，提供包含起算锚点的请求日和冻结日历，按日历前缀逐行核对。省略日历时从视图清单读取。旧接口不提供日期会读全表，仅用于获准读取全部数据的任务。已由上游截好的文件只能证明本次收到哪些行。不要据此推断上游从未读取窗外数据。

`load_view(start=..., end=...)` 限定表格解码和返回日期，但文件指纹核对会读取整个 Parquet 的字节。不能把该参数描述为“测试集文件字节绝对未读取”。标签成熟、训练隔离、预处理拟合和可知时点仍由研究调用方负责。

不要将日内事后成交量、整日均价或事后修订信息提前放入决策特征。账户对执行价格的使用与研究特征的可知时点是不同约定，必须分别写清楚。

[下一篇：运行环境](08-environment.md)
