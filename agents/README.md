# 角色协作与文件交接

[交接前核对](../docs/research-controls.md)由决策者冻结方向、反证、时钟、研究目标和预算。执行者保留每次尝试与失败原因。复核者保留异议，策略最终决定由使用者作出。角色可以由人或外部模型担任。

[第一次组织任务](../docs/README.md#agent) · [发送信号、核对接收或退回问题](../specs/research-handoff.md#exchange)

## 从可运行的研究任务开始

| 选择一边 | 想创建新材料 | 给审核者看什么 |
| --- | --- | --- |
| [因子](../docs/factor-workflow.md) | `python -m engine.factors init --out runs/my-factor-study` | 切分、基线、数据接触与完成记录、抽检、待批请求和前向状态 |
| [策略](../docs/strategy-workflow.md) | `python -m engine.strategies init --out runs/my-strategy-study` | 研究卡、账户与基准、开发提名、封存指纹和复核原因 |

第一次可把 `init` 换为 `demo`，写到另一个新目录。登记负责人和决定编号时，请使用当前研究的实际记录。合成样例仅用于演练。

## 单轮回放的文件交接

从[因子回放](../docs/factor-replay.md)或[策略回放](../docs/strategy-replay.md)取得本端的 `task.json`。决策者锁定输入和候选后，执行者使用本端的 `run --task` 执行一轮。`receipt.json` 留下输入指纹、运算结果或失败原因。下一步由人或外部 Agent 决定。个人入库需要单独执行 `add`。

## 完整研究的角色说明

在你自己的工作区为本次任务复制一份空白决策单和一份执行回执，保留这里的模板供下一次使用。先选一个系统，再选该系统的 Skill。只做单项统计时可直接按[操作说明](../docs/README.md)使用组件。

因子端和策略端各自使用一套任务内的决策、执行及可选审阅角色。两套系统的任务标识、切分、回执、验收与资产归档分别管理。共用角色说明只是模板复用，不存在由这里统一指挥两端的总控 Agent。

| 内容 | 入口 |
| --- | --- |
| 决策职责 | [决策者](roles/decision-maker.md) |
| 工程职责 | [执行者](roles/executor.md) |
| 独立审阅设计 | [审核者](roles/reviewer.md) |
| 项目提示词 | [工作流](prompts/project-workflow.md) |
| 因子技能 | [SKILL.md](skills/factor-research/SKILL.md) |
| 策略技能 | [SKILL.md](skills/strategy-research/SKILL.md) |
| 上下文续接 | [SKILL.md](skills/context-handoff/SKILL.md) |
| 空白决策单 | [decision-brief.md](handoff_templates/decision-brief.md) |
| 空白执行回执 | [execution-receipt.md](handoff_templates/execution-receipt.md) |
| 空白签发单 | [review-signoff.md](handoff_templates/review-signoff.md) |

决策与执行的分工来自现行研究工作流；独立审核者由使用者安排。这里没有模型 API 调用、自动会话隔离或签发服务。分工原则和配置方式见 [角色与模型](../docs/02-roles-and-models.md)。

技能使用 YAML 元数据加 Markdown 正文的目录形式。移植时需确认运行环境如何发现技能、提供工具和绑定会话；正文中的检查仍须由具体执行过程实现。

跨系统协作采用 [可选对接协议](../specs/research-handoff.md)。接收工件不等于继承提供方的任务、权限或验收结论；接收方仍在自己的研究系统内决定是否采用。
