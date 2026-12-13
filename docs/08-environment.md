# 08 · 运行环境与验证入口

[扩展示例](research-controls.md)中的 clocks、variants 只需基础依赖。models 额外需要与本机平台匹配的 PyTorch。模型目录请使用新的明确子目录，不能含上级跳转。

## 下载与安装

[下载 main 的 ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip)并解压，或用 Git 克隆。进入同时包含 `engine/`、`requirements.txt` 和 `README.md` 的目录。以下命令在同一个终端中执行，保留源目录结构。已安装依赖的用户可复用独立环境。

| 想用的部分 | 本机要准备什么 | 使用者需提供的文件 |
| --- | --- | --- |
| 单条定义、备份、离线报表 | Python 3.11+ 含标准库 `sqlite3`，打开网页用支持 JavaScript 的浏览器 | 一条定义、规则或已有快照。也可先用[两个模板](personal-libraries.md) |
| 两项研究演练、报表完整输入、回放、评估和交接 | 64 位 Python 3.12 为推荐环境，普通 CPU、pip、[四个包](../requirements.txt) | `demo` 自带合成输入，无需数据账号、外部数据库、GPU、模型密钥或 Office |
| 自己的研究 | 上述环境和有权限使用的数据。完整研究还需自己的假设、时点规则、样本与账本 | [评估和诊断文件](README.md)、[行情映射](07-bring-your-own-data.md)或[预先确定的任务](../agents/README.md) |
| 张量计算、模型或全部测试 | 依下表准备可选依赖，部分模块需要 CUDA | 模型参数和运行资源由调用者准备 |

**Windows PowerShell**。安装 Python 时若没有 `py` 命令，可将第一行的 `py -3.12` 改为已安装的 `python`。直接调用虚拟环境解释器，无需更改 PowerShell 执行策略。

```powershell
py -3.12 -m venv .venv
$PY = ".\.venv\Scripts\python.exe"
& $PY -m pip install -r requirements.txt
& $PY -c "import sys, sqlite3, numpy, pandas, scipy, pyarrow; print(sys.version, 'OK')"
& $PY -m engine.factor_replay demo --out runs/first-factor
```

**macOS / Linux**。使用带 `venv` 和 pip 的 Python 3.11 以上解释器，若用其他版本，请替换第一行的 `python3.12`。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -c "import sys, sqlite3, numpy, pandas, scipy, pyarrow; print(sys.version, 'OK')"
python -m engine.strategy_replay demo --out runs/first-strategy
```

示例可互换。看到 `OK` 仅说明依赖可以导入。再查看输出目录中的 `receipt.json`，因子示例预期成功 1 项、失败 1 项，策略示例预期 `completed`。继续用[首页命令](../README.md)时，在 PowerShell 里把开头的 `python` 换为 `& $PY`，新终端重新定义 `$PY`。也可以用 `.\.venv\Scripts\python.exe` 直接替换 `python`。

- `No module named engine` 通常表示工作目录不对。不要进入 `engine/` 后执行。
- 找不到依赖时，用同一个解释器执行 `-m pip install -r requirements.txt`。首次在线安装需要能访问包源，离线环境需自己备好匹配系统和 Python 版本的包。
- 输出目录已存在时，修改 `--out`。如果是已经初始化的个人库，直接 `add`，不要重建。
- 只查登记记录可跳过数值依赖。只打开已生成的 HTML 时不需要运行 Python。

本次在 Windows 的既有环境验证。未在全新机器、macOS 或 Linux 上安装实测，依赖没有锁定到全平台版本。内存和磁盘用量随面板、候选和曲线规模变化，没有测定通用最低配置。

安装完成后选择任意一项运行。详细输出与逐步换表见[因子操作](factor-workflow.md)和[策略操作](strategy-workflow.md)。

```sh
python -m engine.factors demo --out runs/factor-study
python -m engine.strategies demo --out runs/strategy-study
```

## 依赖按组件选择

| 依赖 | 用途 | 前提 |
| --- | --- | --- |
| NumPy、pandas | 面板、标签、账户、统计、归档 | 主要数值组件需要 |
| SciPy | 训练案例的秩与正态分位变换，以及统计计算 | 相关模块需要 |
| PyArrow | 数组列 Parquet 与试验收益读写 | 读取相关格式时需要 |
| PyTorch | 公式算子、因子统计和张量模型包 | 公式可跟随输入设备；部分因子评价显式要求 CUDA |
| pytest | 已有合成数据测试 | 仅运行测试时需要 |
| scikit-learn | 已有 Ridge 合成测试的对照模型 | 测试依赖；训练案例的主实现使用 NumPy 求解，不依赖它 |
| LightGBM | 树模型原生文本保存与加载 | 可选模型功能；不是所有模块必需 |
| pywin32 | Windows 系统回收站 | 仅 Windows 回收组件需要 |

`Examiner` 与 `daily_correlation_matrix` 在 [因子统计](../engine/factor_lib/metrics.py) 中显式使用 CUDA；导入模块成功不表示 GPU 计算已经验证。兼容的显卡、驱动、运行库与张量库版本由使用者准备。本仓库没有增加 CPU 回退。

模型包的线性和规则路径可使用 NumPy；树与张量路径按需加载对应依赖。Windows 回收站函数不具备跨平台回收实现，不能在其他平台悄悄改为永久删除。

## 验证入口

先激活使用者自己的依赖环境，再从仓库根目录运行已有的数据库无关测试。本次在 Windows 上执行完整测试时先加载 PyTorch。

```sh
python -c "import torch, pytest; raise SystemExit(pytest.main(['tests','-q','-p','no:cacheprovider']))"
```

[测试目录](../tests/README.md) 列出覆盖范围。测试使用合成输入和临时参数包，不需要作者数据库。它们不是市场回测，不能说明策略盈利、历史数据完整或所有硬件均兼容。

### 首版验证记录

首版 v9.0.0 的已有测试结果为 **25 passed**，用时约 4 秒。24 个所选 Python 文件的逻辑 AST 对照一致，仅忽略已登记的导入与路径变换；`compileall` 及 21 个公开业务/范例模块的导入检查通过。

初次直接启动解释器时，Windows 环境缺少 Conda 的动态库路径，Ridge 合成测试触发原生数值库异常；补齐该进程环境后，张量库在其他数值库之后加载又出现 `shm.dll` 的 `WinError 127`。激活对应环境并先导入张量库后，全部测试通过。未修改业务代码或测试，也未安装依赖。以上命令记录本次有效的加载顺序，不能视为所有 Windows 环境的通用修复。

| 首版检查环境 | 版本 |
| --- | --- |
| Python | 3.12.16 |
| NumPy / pandas / SciPy | 2.5.4 / 3.1.0 / 1.18.1 |
| PyTorch / PyArrow | 2.14.1+cu126 / 26.0.0 |
| pytest | 9.2.0 |
| LightGBM / scikit-learn | 4.7.0 / 1.9.1 |
| pywin32 | 312 |

版本表记录首版验证环境，不是逐个版本测试过的兼容范围。没有执行真实研究、GPU 大面板计算、跨平台验证或回收站删除。执行完整研究所需的行情、基准、决策单、独立样本和试验账本均需使用者自行准备。

## 报表和平台

[个人库](personal-libraries.md)和直接生成命令共用同一套原版模板。清单、输入、输出目录都由使用者指定。查看页面时打开输出目录的 `dashboard.html`。

- [因子报表](factor-reports.md)自动生成五页 Excel。工作簿样式来自原生成器对纯合成输入的输出，写表使用 Python 标准库，保留表头、筛选、条件格式和跨页公式。打开 Excel 用支持 XLSX 的表格软件，各软件渲染字体和重新计算公式的行为可能不同。
- [策略报表](strategy-reports.md)自动生成 HTML、汇总 CSV 和 Markdown，支持不同资金档与窗口。只有一条净值线时不能推断其他档位的成本和成交。

[下一篇：已知限制](09-known-limitations.md)
