# 因子研究代码

[操作与字段说明](../../docs/factor-workflow.md) · [规范](../../specs/factor-research.md) · [输入模板](../../examples/factor_research/README.md)

`python -m engine.factors demo --out runs/factor-study` 独立演练。`init --out runs/my-factor-study` 只复制空白模板。假设、方向、角色、决定编号和数据由使用者提供；本包不调用策略工作流或模型服务。

| 阶段 | 实现 | 复用接口 |
| --- | --- | --- |
| 切分与跨批登记 | [validation/registry.py](validation/registry.py) | `expand_folds`、`record_uses`、`record_screen_completed`、`register_rolling_test`、`check_registered_test` |
| 公式预检 | [signals/structure.py](signals/structure.py) | `inspect_formula`；调用 [标准库解析器](../formula/parser.py) |
| CPU 开发评分 | [screening/scores.py](screening/scores.py) | `screen_candidate`；复用已有 `factor_eval`，只接预截开发表 |
| 分层抽检 | [screening/audit.py](screening/audit.py) | `draw`、`estimate`，保留未知和未完成的分母 |
| 精验草稿 | [validation/prepare.py](validation/prepare.py) | `prepare_request`，不代替审批 |
| 分类判据 | [evaluation/admission.py](evaluation/admission.py) | `admission_plan`、`evaluate_admission`、`validate_admission` |
| 配对与风格 | [evaluation/diagnostics.py](evaluation/diagnostics.py) | `evaluate`，接收逐日账户及可选逐股证据 |
| 前向窗口 | [validation/registry.py](validation/registry.py) | `freeze`、`commit_signals`、`open_final`、`close_final` |
| 演练编排 | [workflow.py](workflow.py) | `initialize`、`demo`，新输出目录，不覆盖原件 |

登记、分类规则、配对诊断、抽检、草稿与结构检查抽取自原系统相应实现。公开适配取消生产路径、固定模型身份和自动读取私人历史；增加使用者角色、显式目录、合成边界与输入说明。分类阈值和主要计算口径保留；CPU 分数入口是原有独立评分器的阶段连接，不声称移植了完整 GPU 市场快筛。

推荐由 [factor_usage](../report/factor_usage.py) 统一处理，个人登记与原版报表继续使用 [factor_library](../factor_library.py)。原有评分、回放、公式计算和个人库入口保留。
