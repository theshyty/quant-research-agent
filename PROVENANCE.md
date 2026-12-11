# 来源与方法归属

本仓库的工程组件和规范分别提取自作者相互独立的因子研究系统和策略研发系统。同仓展示不改变两套系统的边界，双方可按协议选择对接。公开整理保留所选函数、计算规则和案例参数，只机械调整导入及路径；新写的说明、导航和交接模板用于解释公开范围。完整来源映射由作者在发布检查中保留，避免公开本机路径与研究档案。

## 已有统计方法

| 方法 | 公开实现 | 来源及归属 |
| --- | --- | --- |
| PBO / CSCV | [过拟合诊断](engine/overfit/diagnostics.py) | Bailey、Borwein、López de Prado、Zhu，*The Probability of Backtest Overfitting*，2017；[论文记录](https://escholarship.org/uc/item/4w1110bb) |
| DSR | [过拟合诊断](engine/overfit/diagnostics.py) | Bailey、López de Prado，*The Deflated Sharpe Ratio: Correcting for Selection Bias, Backtest Overfitting and Non-Normality*，2014；[论文记录](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551) |
| 正态分位数近似 | `diagnostics._norm_ppf` | 源码标注采用 Acklam 近似；该数值方法不属于本项目原创 |
| Ridge、秩变换、相关性、HAC | [训练案例](examples/strategy_batch/rolling_fit.py)、[标签与统计](engine/screen/labels.py) | 通用统计工具；工程组合及研究约束不意味着这些算法由作者提出 |

上述论文说明方法来源，不为本项目的市场表现或全部实现细节背书。

[因子规范](specs/factor-research.md) 和 [策略规范](specs/strategy-research.md) 另保留研究方法与架构灵感的参考清单。规范列出某篇文献，不代表其代码被移植，也不代表本项目逐篇完成了复现。本次只对上表 PBO、DSR 的论文记录做了独立核对，其余规范引用按原来源保留，不将未核实题名或年份包装成已验证文献。

现行规范还保留 AlphaAgent、QuantaAlpha 等流程参考，具体来源见规范中的引用。参考这些流程不意味着本项目声称相关框架或算法为原创；本仓库展示的是自身的研究职责组织、工序约束和工程实现。

## 软件依赖

代码使用 Python 生态中的 NumPy、pandas、SciPy、PyArrow、PyTorch 及 pytest；可选功能涉及 LightGBM、Windows pywin32。依赖清单和用途见 [环境说明](docs/08-environment.md)。这些第三方库有各自的作者和许可证，本仓库不附带它们的安装包或声称其原创归属。

保留来源代码中已有的方法注释。公开版没有另行添加项目许可证；代码可见性不应被解释为替第三方内容授予许可。
