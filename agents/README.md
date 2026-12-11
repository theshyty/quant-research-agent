# 角色协作与文件交接

这里公开研究职责、技能说明和空白交接模板，供使用者接到自己的会话与工具环境。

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

决策与执行的分工来自现行研究工作流；独立审核者是待接入的角色契约。这里没有模型 API 调用、自动会话隔离或签发服务。默认配置、设计理由和替换状态见 [角色与模型](../docs/02-roles-and-models.md)。

技能使用 YAML 元数据加 Markdown 正文的目录形式。移植时需确认运行环境如何发现技能、提供工具和绑定会话；正文中的检查仍须由具体执行过程实现。
