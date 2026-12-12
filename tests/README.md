# 数据库无关测试

这些测试来自现有工程，使用合成输入和临时目录，覆盖所选组件的具体行为。

| 文件 | 覆盖范围 |
| --- | --- |
| [test_models.py](test_models.py) | 模型保存/恢复、清单、指纹篡改、折日期、路径和大小边界 |
| [test_overfitting.py](test_overfitting.py) | CSCV 对照计算、诊断接口、DSR、延迟/参数邻域及账户预设 |
| [test_account_analytics.py](test_account_analytics.py) | 共同样本相关性、区间定位、合成账本费用与公司行动、ST 和退市检查 |

激活自己的依赖环境后，从仓库根运行。首版 Windows 验证采用先导入张量库的加载顺序：

```sh
python -c "import torch, pytest; raise SystemExit(pytest.main(['tests','-q','-p','no:cacheprovider']))"
```

首版 v9.0.0 检查为 **25 passed**。环境、首次动态库加载失败及处理条件如实记录在 [环境说明](../docs/08-environment.md)。其他环境中是否跳过树、张量或平台功能，以实际输出为准；不要把跳过记成通过。测试不会连接作者数据库，也不替代真实研究数据的检查或市场样本验证。
