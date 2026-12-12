# 来源与方法归属

本仓库的工程组件和规范分别提取自作者相互独立的因子研究系统和策略研发系统。同仓展示不改变两套系统的边界，双方可按协议选择对接。首版对所选源码做导入和路径适配，保留原始案例参数。后续维护增加了三个独立文件入口，并修复公开版的账户时序、状态审计、净值和过拟合统计边界。两套单轮回放复用已有标签、统计和撮合组件。公开版直接复用两端原有的看板模板、交互和报表生成逻辑。原有批次路径改为从使用者的输入清单读取。[因子工作簿](engine/report/factor_excel.py)根据本机原生成器处理合成数据得到的[样式](engine/report/factor_excel_style.json)写入，原版字段、公式和排版规则在[报表源码](engine/report/factor_payload.py)中。策略端沿用[看板生成](engine/report/strategy_report.py)和[总表导出](engine/report/strategy_tables.py)。仓库不包含作者填好的工作簿或私有运行环境。具体变化见[版本记录](CHANGELOG.md)。完整来源映射由作者在发布检查中保留，避免公开本机路径与研究档案。

## 规范与流程图

[因子研究流程](docs/factor-workflow.md)和[日线策略研究流程](docs/strategy-workflow.md)从作者的两个独立研究系统中提取。公开版保留公式、抽检、登记、冻结与复核中可复用的逻辑，使用自备输入、空表和合成样例，移除了对作者数据、账户、固定人员和模型的依赖。真实研究的证据须由使用者独立提供。

[策略 v9.3](specs/strategy-research.md)分为主规程、决策表、方法和证据四份。[旧版 v9.2](specs/strategy-v92.md)仅供复现，原附录数值未在公开工程独立复现。代码中的项目阈值与演练数字都没有跨市场普适性的保证。

[六张英文图](docs/01-pipeline-overview.md)依据两个系统的操作顺序与实际证据分支绘制，使用[仓库内的 Python 源码](docs/assets/draw_workflows.py)生成。图中同时有研究者的工作和软件可执行的步骤。[实现范围](docs/09-known-limitations.md)列出了覆盖与缺口。

## 已有统计方法

| 方法 | 公开实现 | 来源及归属 |
| --- | --- | --- |
| PBO / CSCV | [过拟合诊断](engine/overfit/diagnostics.py) | Bailey、Borwein、López de Prado、Zhu，*The Probability of Backtest Overfitting*，2017；[论文记录](https://escholarship.org/uc/item/4w1110bb) |
| DSR | [过拟合诊断](engine/overfit/diagnostics.py) | Bailey、López de Prado，*The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality*，2014；[论文记录](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551) |
| 正态分位数近似 | `diagnostics._norm_ppf` | 源码标注采用 Acklam 近似；该数值方法不属于本项目原创 |
| Ridge、秩变换、相关性、HAC | [训练案例](examples/strategy_batch/rolling_fit.py)、[标签与统计](engine/screen/labels.py) | 通用统计工具；工程组合及研究约束不意味着这些算法由作者提出 |

上述论文说明方法来源，不为本项目的市场表现或全部实现细节背书。

[因子规范](specs/factor-research.md) 和 [策略历史规范](specs/strategy-v92.md) 另保留研究方法与架构灵感的参考清单。规范列出某篇文献，不代表其代码被移植，也不代表本项目逐篇完成了复现。其余规范引用按原来源保留。

现行规范还保留 AlphaAgent、QuantaAlpha 等流程参考，具体来源见规范中的引用。参考这些流程不意味着本项目声称相关框架或算法为原创；本仓库展示的是自身的研究职责组织、工序约束和工程实现。

## 软件依赖

代码使用 Python 生态中的 NumPy、pandas、SciPy、PyArrow、PyTorch 及 pytest；可选功能涉及 LightGBM、Windows pywin32。依赖清单和用途见 [环境说明](docs/08-environment.md)。这些第三方库有各自的作者和许可证，本仓库不附带它们的安装包或声称其原创归属。

保留来源代码中已有的方法注释。公开版没有另行添加项目许可证；代码可见性不应被解释为替第三方内容授予许可。
