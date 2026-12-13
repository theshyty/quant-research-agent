# 因子独立研究工作流

[信息窗口与筛选路线](research-controls.md)说明如何增加同期限基准列，使用 stable、recent、event 和 --active-only，或用 admission --queue 保存达标候选。普通演练继续用简单 Rank IC 诊断。

这条流程从本人填写的任务、交易日历和分数表开始，生成开发诊断、抽检队列、精验待审材料、用途结果及前向登记。它不要求运行策略系统，也不会自主生成市场假设、批准研究或连接作者数据库。

![Independent factor research workflow](assets/factor-research.svg)

## 先运行一份完整合成演练

在仓库根目录、已安装基础依赖的 Python 环境中运行：

```bash
python -m engine.factors demo --out runs/factor-study
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-study/records.json
```

使用新的输出目录。已有个人库直接执行最后一条。演练在 CPU 上运行，不导入 Torch；公式语法和预算检查本身只需标准库。分数计算用既有 `factor_eval`，完整批次不需要数据库或模型服务。

预期结果：两份事前定义的合成公式完成 Train/Dev 计算，演示筛选结果依次为 `true`、`false`；抽检队列有 2 项，尚未填写复核结果，保留全部分母；没有决定编号的精验请求被拒绝；正式准入因缺少证据而停止；前向窗口已冻结但返回“待新增未见样本”。`records.json` 的个人登记只展示合成开发结果。结果见 `receipt.json`，不应出现正式通过或已经完成独立验证的声明。

`synthetic-approved-request.json` 是演练专用的虚构批准，用于验证登记接口；不能复制为真实研究的批准材料。模板中的 `decision_id` 保持空值。

## 用户名和目录填写在哪里

```bash
python -m engine.factors init --out runs/my-factor-study
```

该命令复制 [空白模板](../examples/factor_research/templates/)；不会分配真实日期或签发决定。

| 文件或字段 | 由使用者填写的内容 |
| --- | --- |
| `split.json` 的 `roles.decision_maker`、`roles.executor`、`roles.reviewer` | 本人或外部 Agent 的可辨认名称，不需要作者账号或模型名；`owner` 与决策者一致 |
| `batch_id`、`decision_id` | 本人批次编号及对应书面决定编号；没有批准时留空并停在草稿阶段 |
| `view.json` | 本人交易日历、起止、数据版本和冻结输入清单的 SHA-256；日历按交易日递增且不重复 |
| `split.json` | 明确 Train / Dev / Test 日期，或固定长度 `walk_forward`；`view_version`、`view_sha256` 与视图相同 |
| `candidate.json` | 本人的经济假设说明、公式、方向、用途、期限、角色与相同切分；审批前先生成规则清单 |
| `baseline.json` | 实际使用的基线因子编号数组，没有默认 30 项，也不使用作者因子池 |
| `forward-plan.json` | 新增未见窗口、全部比较臂、真实基线、成本、试验总数、成熟下限和揭晓点 |
| `--registry data/factor-research/validation.sqlite` | 本人长期保存的跨批次接触登记库；真实研究各批次共享它，不能通过换库绕过历史接触 |
| `--input`、`--out` | 本人文件和新的输出位置，可使用相对路径或本人绝对路径；不覆盖已有输出 |

角色名与 SHA-256 用于追踪和一致性检查，不构成身份证明、数字签名或外部审核认证。已经通过其他工具看过的结果须主动登记；程序无法发现未提交给它的接触。

## 按手上的材料选择阶段

| 入口 | 输入 | 结果及停止条件 |
| --- | --- | --- |
| `registry folds` | 决策者锁定的切分、完整交易日历 | 逐折起止、隔离、重复测试日；隔离不足或无成熟标签停止 |
| `structure` | 候选、可选同期参考公式 | 深度、节点、窗口、相似度；参考集缺失时明确“结构去重待核” |
| `screen` | 预截开发分数表、切分、候选、本人登记路径 | 分别保存 Train/Dev 的 IC、分组和覆盖；接触与成功完成分开记账 |
| `audit draw` / `audit estimate` | 同批同折快筛全集、开发后段、复核结果 | 分层抽检与漏检率；未抽中和未完成均保留分母，不当作否决 |
| `prepare` | 同折候选、快筛、事前规则、实际基线 | 未批准精验草稿；身份、日期、规则或指纹混用停止 |
| `registry register-test` | 决策者确认后的完整草稿、视图 | 记录所有候选和基线的历史诊断接触；重复同请求可重试，改基线或清单不能覆盖 |
| `admission` | 提供方按冻结规则提交的逐段证据及可选审核决定 | 分列机械判定、审核与标准条件；缺证停止，不能只提交“通过” |
| `diagnose` | 同窗、同成本、同预算日收益和可选截面 | 原池、增配、真实替换与风格诊断；没有共同股票日则拒绝，缺费用或风格则留空 |
| `registry freeze/signals/open/close` | 事前全臂计划、每日预测、到期证据 | 新窗口占用、逐日存证、唯一揭晓和整批结案 |

每条阶段命令支持 `--help`。常见调用如下，先把模板和输入填写完毕：

```bash
python -m engine.factors registry folds --input runs/my-factor-study/split.json --view runs/my-factor-study/view.json --out runs/my-factor-study/folds.json
python -m engine.factors structure --spec runs/my-factor-study/candidate.json --out runs/my-factor-study/structure.json
python -m engine.factors screen --spec runs/my-factor-study/candidate.json --plan runs/my-factor-study/split.json --view runs/my-factor-study/view.json --fold 1 --input runs/my-factor-study/scores.csv --registry data/factor-research/validation.sqlite --out runs/my-factor-study/screen
python -m engine.factors admission --spec runs/my-factor-study/candidate.json --plan --out runs/my-factor-study/admission-plan.json
python -m engine.factors prepare --plan runs/my-factor-study/split.json --fold 1 --baseline runs/my-factor-study/baseline.json --candidate runs/my-factor-study/candidate.json runs/my-factor-study/screen/screen.json runs/my-factor-study/admission-plan.json --out runs/my-factor-study/test-request.json
```

`prepare` 可重复传入 `--candidate SPEC SCREEN RULES`，一次包含本批本折的完整获选名单。`--reference reference.json` 接受含 `factors` 数组的同期公式清单。公式解析不执行 Python；预算检查不等于字段可用、算子已实现或因果前缀测试已通过。

## 分数表与开发数据的边界

`screen` 接收 CSV 或 Parquet，字段沿用 [factor_eval](../engine/factor_eval.py)：

| 字段 | 单位与要求 |
| --- | --- |
| `signal_date` | `YYYY-MM-DD`，保留本折 Train 起点到 `screen_date` 的完整信号日轴，包括隔离区间和无有效标签的日子 |
| `sid` | 字符串证券编号，保留前导零；与日期组成唯一主键 |
| `score` | 提供方按事前公式计算的分数；可以缺失，方向只对齐一次 |
| `label` | 按信号日对齐的 H 日成熟收益小数；未成熟与不可评价留空 |
| `eligible` | 可选布尔资格；提供方负责双日过滤与原始字段核验 |

本入口读取的是**事前截好的文件**。`input_scope` 必须是 `precut_development`，程序核对日期范围和完整日历，但不宣称文件读取器从物理上隔绝了未来字节，也不认证提供方从未见过未来标签。先在自己的数据读取端限制开发前缀；包含其他日期的文件会停止并保留读取接触。

各段按 `T → T+1 → T+1+H` 保留段内成熟信号，末端标签不计入绩效。完整 Test 只在候选定义与元数据中登记；`screen` 不评价它。CSV 的基础资格、标签时点和市场适用性需要使用者自行确认。

`screen_policy={"metric":"rank_ic","minimum":0.0}` 是可选、事前声明的简单诊断规则。空缺时 `passed`、`distance` 保持 `null`，等待专项复核。它不能替代正交残差、真实池增量、基准超额和完整准入门槛。

已有完整快筛结果时可直接交给 `prepare`。接触与完成应通过 `registry record --input uses.json`、`registry screen-complete --input screen.json` 分别登记，并使用同一 `--registry`。完成记录要求已有同批、同折、同公式、同开发截止和同切分指纹的接触。接口不会把输入文件中的自报“完成”直接当作批准。

## 精验、用途与独立前向

![Factor audit and forward evidence lifecycle](assets/factor-validation.svg)

审核材料必须与冻结规则、方向、主期限、样本和角色一致。`admission` 的原阈值使用 H00852；自定义基准只进入相应诊断，不自动转为原标准准入。`benchmark_verified` 由提供方核实后填写；程序不会凭一个布尔值取得外部认证。`--validate` 复算标准条件与审核材料，真实执行 Test 的调用方还应使用 `registry.check_registered_test` 复核登记绑定。个人库 `add` 独立服务记录与展示，不承担正式准入签发。

推荐池只有一份实现：[factor_usage.py](../engine/report/factor_usage.py)。旧 `engine.factor_lib.metrics.select_pool` 仍可调用，默认 `top_k=None`；报表与指标同用六类用途。31 个独立合格项可选出 31 个；显式上限只截最多项，空池不补足。过滤用途没有线性权重，条件未知时权重为零。

前向计划必须在冻结日和已知数据之后；同一市场窗口不能分给重复试验。`signals` 只能当天登记全臂指纹，不能补录。到期 `open` 要求完整交易日历、冻结时历史数值前缀的提供方核验凭证和全部成熟信号。公开版不自动比对作者行情。打开后即记为已使用；`close` 必须提交全部臂的结果指纹或明确失败原因。样本不足不能延长原窗口、替换基线或删去失败臂。

## 产物与复核

合成批次的 `screen-positive/`、`screen-negative/` 内保留每日 IC、分组收益、组内应有/实评数量和摘要；`audit-*` 是冻结母集、匿名队列和待复核分母；`admission-plan.json` 与 `test-request.json` 是重算的规则及未批准草稿；`paired-*` 是单独的合成日账户对照，缺少的逐股风格证据会注明；`forward-*` 为尚待新增样本的冻结材料。

原七份因子资料已逐项适配：切分、候选、基线、前向计划作为空模板；快筛、规则清单、批准草稿作为可重算的合成预期输出。[样例目录](../examples/factor_research/README.md)把二者分开。不要用示例批准替代真实决定，也不要把合成统计并入正式研究证据。

源码见 [engine/factors](../engine/factors/README.md)，规范见 [factor-research.md](../specs/factor-research.md)，原版报表换源见 [factor-reports.md](factor-reports.md)。测试 [test_factor_workflow.py](../tests/test_factor_workflow.py) 使用独立目录或内存登记库，覆盖折次、角色、重复请求、改基线、计算中断、空池、31 项、缺审批、未成熟前向及重复揭晓。
