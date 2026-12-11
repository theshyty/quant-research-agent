# 本地配置样例

配置只给出字段与占位路径，使用者填入自己的数据位置。

| 文件 | 用途 |
| --- | --- |
| [active_view.example.json](active_view.example.json) | `view_dir` 指向自己的数组列 Parquet 视图 |

将样例另存为 `configs/active_view.json` 后修改路径；不要把含个人路径的实际配置提交到仓库。默认视图位置为仓库根下 `data/view/`，默认基准为 `data/benchmark.csv`；这些数据文件均不提供。

相对路径相对于运行进程的工作目录，建议从仓库根运行，或在自己的配置中使用明确的绝对路径。也可以直接向参考适配器的 `load_view` 传入目录。结构要求见 [自备数据](../docs/07-bring-your-own-data.md)。
