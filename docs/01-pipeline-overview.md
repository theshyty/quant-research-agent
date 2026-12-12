# 01 · 从一个研究问题开始

有公式或因子分数时打开左边。已有选股规则、目标权重或账户收益时打开右边。两边都可以独立交付，自行维护研究记录和个人库。

![Two independent research systems and an optional signal exchange](assets/pipeline.svg)

## 根据手里的证据选入口

| 手里的材料 | 对应的操作 | 首先要判断的事 |
| --- | --- | --- |
| 因子假设或候选表 | [因子研究图](assets/factor-research.svg) · [操作](factor-workflow.md) | 注册了什么方向、日期和对照，已经接触过哪些结果 |
| 因子验证结果 | [用途图](assets/factor-validation.svg) · [判据](../specs/factor-research.md) | 证据支持排序、风险、拥挤还是状态判断，能否在原池上提供增量 |
| 策略假设、行情或模拟账户 | [开发图](assets/strategy-research.svg) · [操作](strategy-workflow.md) | 谁参加选优，哪条路径有机会进入独立样本，首选和回退是否已封存 |
| 试验账本和样本外结果 | [复核图](assets/strategy-admission.svg) · [决策表](../specs/strategy-admission.md) | 哪些材料缺失，哪项条件阻断，哪些结论可以单独成立 |
| 希望跨系统复用预测 | [交接图](assets/handoff.svg) · [协议](../specs/research-handoff.md) | 可以在什么时刻、哪个窗口、哪项任务上使用这批信号 |

完成个人登记后，两边使用各自的 HTML 看板。因子端同时生成五页 Excel，策略端同时生成 CSV 和 Markdown 汇总。见[个人库](personal-libraries.md)。

## 读图方法

下载后打开 [workflows.html](workflows.html)。用菜单切换六张图，窄屏可用 **Actual size** 按原尺寸平移。GitHub 阅读器可直接点击上表的 SVG。维护者修改 [draw_workflows.py](assets/draw_workflows.py) 后，在仓库根目录用 `python docs/assets/draw_workflows.py` 重建图形，只需 Python 标准库。

- 主路径按证据准备顺序排列。右侧浅黄色分支标出应当补资料、退回或暂停的情形。
- 角色批准、外部行情和真实账户由使用者负责。只有明确列出命令的步骤可以在终端执行。
- 一份记录可以保存失败或待复核的结果。个人登记、研究资格、独立计数和资金适用性分别报告。

[下一篇 · 角色分工](02-roles-and-models.md) · [查看实现范围](09-known-limitations.md)
