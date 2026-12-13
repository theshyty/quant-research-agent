# 数据库无关测试

测试使用合成输入和临时目录。Windows 验证结果见[运行环境](../docs/08-environment.md)。

| 文件 | 覆盖范围 |
| --- | --- |
| [信息时钟与筛选](test_research_routes.py) | 版本、成熟日、周期血缘、稀疏事件与软项复核 |
| [策略扩展](test_research_upgrade.py) | 保护目标、模型重载、实际清仓与待审单 |
| [因子研究](test_factor_workflow.py) | 交易日、结构、筛选、抽检、审批、基线和前向登记 |
| [基准前缀](test_benchmark_prefix.py) | 请求截止日、日历核对与越界读取 |
| [日线成交](test_execution_boundaries.py) | 缺指定价格、缺容量、缺限价和无法退出 |
| [策略抽样](test_strategy_screening.py)与[独立性](test_strategy_independence.py) | 纸面筛选、账户配对及候选冲突 |
| [v9.3 统计](test_strategy_statistics_v93.py)与[单一路径](test_strategy_single_path.py) | 基准、角色、试验数、相对失效、旧版快照与看板 |
| [策略研究](test_strategy_workflow.py) | 登记、封存篡改、独立样本与分期复核 |
| [因子回放](test_factor_replay.py) | 冻结候选、成熟标签、因果时点、历史不足及原样重放 |
| [策略回放](test_strategy_replay.py) | 账户和费用、角色、任务指纹、可选交接和样本冲突 |
| [因子原版报表](test_factor_report.py) | 完整输入、月表、用途、聚类和原版页面 |
| [五页 Excel](test_factor_excel.py) | 版式、数据、公式、条件格式及边界情况 |
| [策略原版报表](test_strategy_report.py) | 账户档位、窗口、曲线、归档与汇总表 |
| [个人库](test_personal_library.py) | 空库、冲突回滚、快照迁移、证据和看板重建 |
| [因子入口](test_factor_eval.py) | 长表、期限、分数方向、资格、标签缺失、分组及文件输出 |
| [策略入口](test_strategy_eval.py) | 试验角色、样本切分、七项硬性检查、统计分级、红旗和部署条件 |
| [预测接收](test_handoff.py) | 合成包、文件指纹、主键、时间与已见范围、接收端筛选 |
| [账户边界](test_execution_boundaries.py) | 开盘信息、限价、卖款到账、ST、可卖股数、首日净值与归档差异 |
| [统计边界](test_diagnostic_boundaries.py) | 基准、同窗诊断、亏损概率、零波动、缺失与回撤 |
| [test_models.py](test_models.py) | 模型保存/恢复、清单、指纹篡改、折日期、路径和大小边界 |
| [test_overfitting.py](test_overfitting.py) | CSCV 对照计算、诊断接口、DSR、延迟/参数邻域及账户预设 |
| [test_account_analytics.py](test_account_analytics.py) | 共同样本相关性、区间定位、合成账本费用与公司行动、ST 和退市检查 |

新工作流的定向检查使用以下命令。请先安装[基础依赖](../requirements.txt)和 pytest。

```sh
python -m pytest -q tests/test_factor_workflow.py tests/test_strategy_workflow.py tests/test_strategy_statistics_v93.py tests/test_strategy_single_path.py tests/test_strategy_screening.py tests/test_strategy_independence.py tests/test_benchmark_prefix.py tests/test_execution_boundaries.py
```

只验证基础命令时，在安装[基础依赖](../requirements.txt)和 pytest 后，从仓库根目录运行以下命令。

```sh
python -m pytest -q tests/test_factor_eval.py tests/test_strategy_eval.py tests/test_handoff.py tests/test_factor_replay.py tests/test_strategy_replay.py tests/test_personal_library.py tests/test_factor_report.py tests/test_strategy_report.py tests/test_factor_excel.py
```

完整测试还涉及 scikit-learn、PyTorch、LightGBM 等，按[环境说明](../docs/08-environment.md)准备。本次 Windows 验证先导入 PyTorch。

```sh
python -c "import torch, pytest; raise SystemExit(pytest.main(['tests','-q','-p','no:cacheprovider']))"
```

首版 v9.0.0 的 25 项检查及 Windows 加载问题见[环境说明](../docs/08-environment.md)。其他环境请分别核对通过、失败和跳过的数量。测试不会连接作者数据库，也不替代真实研究数据的检查或市场样本验证。
