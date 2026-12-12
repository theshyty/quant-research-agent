# 因子工作流输入与合成结果

[完整使用说明](../../docs/factor-workflow.md) · [源码](../../engine/factors/README.md)

`templates/` 是本人填写的空模板，`synthetic/` 是从零生成的合成输入与预期输出。前者没有决定编号，后者不是可用于真实研究的批准或结果。

| 原资料用途 | 公开文件 | 类型 |
| --- | --- | --- |
| 交易日切分 | [templates/split.json](templates/split.json) | 填写本人角色、决定、版本、折次与开发截止 |
| 候选定义 | [templates/candidate.json](templates/candidate.json) | 填写假设、公式、方向、用途与相同切分 |
| 快筛结果 | [synthetic/screen.json](synthetic/screen.json) | 可重算的 CPU 合成诊断，不是完整市场筛选 |
| 实际基线 | [templates/baseline.json](templates/baseline.json) | 本人实际成员数组，不填作者资产 |
| 精验规则 | [synthetic/admission-plan.json](synthetic/admission-plan.json) | 由候选重算门槛和指纹，不手改阈值 |
| 待审草稿 | [synthetic/test-request.json](synthetic/test-request.json) | `decision_id=null`，明确尚未批准 |
| 前向冻结 | [templates/forward-plan.json](templates/forward-plan.json) | 新样本到来前填写全臂、成本、成熟下限与揭晓点 |

另有 [view.json](templates/view.json)，用于本人交易日历、起止和数据快照指纹。`python -m engine.factors init --out runs/my-factor-study` 会复制全部空模板。

配套的 [合成候选](synthetic/candidate.json)、[合成切分](synthetic/split.json)、[合成视图](synthetic/view.json)、[合成基线](synthetic/baseline.json)用于复算上述输出；[费后配对输入](synthetic/paired-input.json)可直接交给 `python -m engine.factors diagnose --input <文件> --out <新文件>`，示范账户日收益、成本与实际替换的字段。

完整演练从根目录运行：

```bash
python -m engine.factors demo --out runs/factor-study
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-study/records.json
```

合成预期为：两份公式计算成功、简单诊断一通过一拒绝；2 项抽检待复核；未批准 Test 请求和缺精验证据各自停止；前向尚待新增样本。完整目录中的 `receipt.json` 列出这些状态。`synthetic/` 只保留便于下载和复算的核心 JSON，完整 CSV 与日度结果由演练命令生成。

修改 `synthetic/candidate.json` 或 `synthetic/split.json` 后，需要重新计算相应结果和草稿；不要修改输出的摘要或批准指纹使其看起来匹配。输入的 `roles` 填自己的用户或 Agent 名称，文件位置由命令参数指定。
