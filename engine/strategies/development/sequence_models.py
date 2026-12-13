"""日线排序回归的轻量改编。只接收调用方已按时间隔离的 N×L×C 窗口，不取行情或 Test。"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from ...archive.models import _plain_directory, load_torch_fold, save_torch_fold

MODELS = ("linear", "dlinear", "transformer", "patchtst", "pathformer_lite")


def _attention(width):
    return nn.TransformerEncoderLayer(width, 2, 2 * width, dropout=0.0, batch_first=True, activation="gelu")


class _Patch(nn.Module):
    """每通道复用编码器，按片间注意力建模。多尺度分支另做片内注意力。"""

    def __init__(self, length, channels, size, width, intra):
        super().__init__()
        self.size = size
        self.intra = intra
        count = (length + size - 1) // size
        if intra:
            self.token = nn.Linear(1, width)
            self.within = _attention(width)
            self.offset = nn.Parameter(torch.randn(1, size, width) * 0.02)
        self.project = nn.Linear(size, width)
        self.position = nn.Parameter(torch.randn(1, count, width) * 0.02)
        self.across = _attention(width)
        self.head = nn.Linear(channels * width, 1)

    def forward(self, x):
        n, length, channels = x.shape
        seq = x.transpose(1, 2).reshape(n * channels, 1, length)
        seq = F.pad(seq, ((-length) % self.size, 0), mode="replicate")
        chunks = seq.reshape(n * channels, -1, self.size)
        z = self.project(chunks)
        if self.intra:
            tokens = self.token(chunks.reshape(-1, self.size, 1)) + self.offset
            z = z + self.within(tokens).mean(1).reshape_as(z)
        return self.head(self.across(z + self.position).mean(1).reshape(n, -1))


class DailyRegressor(nn.Module):
    """每个信号日仅用截至当日的完整历史窗口预测一个标量。"""

    def __init__(
        self, name: str, length: int, channels: int, width: int = 16, scales: tuple[int, ...] = (3, 5, 10)
    ) -> None:
        super().__init__()
        if name not in MODELS or min(length, channels) < 1 or width < 2 or width % 2:
            raise ValueError("模型、序列长度、特征数或注意力宽度无效")
        self.config = dict(name=name, length=length, channels=channels, width=width, scales=list(scales))
        self.register_buffer("center", torch.zeros(channels))
        self.register_buffer("scale", torch.ones(channels))
        if name == "linear":
            self.head = nn.Linear(length * channels, 1)
        elif name == "dlinear":
            self.trend = nn.Linear(length, 1)
            self.residual = nn.Linear(length, 1)
            self.head = nn.Linear(channels, 1)
        elif name == "transformer":
            self.project = nn.Linear(channels, width)
            self.position = nn.Parameter(torch.randn(1, length, width) * 0.02)
            self.encoder = _attention(width)
            self.head = nn.Linear(width, 1)
        else:
            multi = name == "pathformer_lite"
            sizes = scales if multi else scales[:1]
            if (
                not sizes
                or any(type(s) is not int or not 1 <= s <= length for s in sizes)
                or len(set(sizes)) != len(sizes)
                or (multi and len(sizes) < 2)
            ):
                raise ValueError("分片大小应互异且不超过历史长度，多尺度至少两项")
            self.paths = nn.ModuleList(_Patch(length, channels, s, width, multi) for s in sizes)
            if multi:
                self.router = nn.Linear(2 * channels, len(sizes))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """输入 N×历史长度×特征数，输出 N 个排序分数。"""
        if x.ndim != 3 or tuple(x.shape[1:]) != (self.config["length"], self.config["channels"]):
            raise ValueError("模型输入轴不符")
        x = (x - self.center) / self.scale
        name = self.config["name"]
        if name == "linear":
            out = self.head(x.flatten(1))
        elif name == "dlinear":
            seq = x.transpose(1, 2)
            trend = F.avg_pool1d(F.pad(seq, (2, 2), mode="replicate"), 5, stride=1)
            out = self.head((self.trend(trend) + self.residual(seq - trend)).squeeze(-1))
        elif name == "transformer":
            out = self.head(self.encoder(self.project(x) + self.position)[:, -1])
        elif name == "patchtst":
            out = self.paths[0](x)
        else:
            weights = self.router(torch.cat((x.mean(1), x.std(1, unbiased=False)), dim=1)).softmax(1)
            out = (weights * torch.cat([p(x) for p in self.paths], 1)).sum(1, keepdim=True)
        return out.squeeze(-1)


def restore(path: Path) -> DailyRegressor:
    """使用安全权重加载器复原结构及训练期标准化参数。"""
    bundle = load_torch_fold(path)
    net = DailyRegressor(**bundle["arch_config"])
    net.load_state_dict(bundle["state_dict"])
    return net.eval()


def compare(
    train_x: torch.Tensor,
    train_y: torch.Tensor,
    dev_x: torch.Tensor,
    *,
    names: list[str],
    train_label_end: str,
    dev_start: str,
    seed: int,
    epochs: int = 5,
    batch_size: int = 64,
    scales: tuple[int, ...] = (3, 5, 10),
    out: Path | None = None,
    weights: list[float] | None = None,
) -> dict[str, torch.Tensor]:
    """同折拟合指定模型并返回开发集预测和固定权重组合。日期为最晚训练标签可知日与首个开发信号日。

    数据轴或时点无效时拒绝。调用方负责逐样本时序、隔离和登记，禁止把测试标签传入。
    out 为本折的新权重目录，参数包汇总沿用 engine.archive.models.write_model_manifest。
    """
    if date.fromisoformat(train_label_end) >= date.fromisoformat(dev_start):
        raise ValueError("训练标签必须在开发信号前成熟")
    if (
        not names
        or not set(names) <= set(MODELS)
        or len(names) != len(set(names))
        or min(epochs, batch_size) <= 0
    ):
        raise ValueError("模型集合或训练参数无效")
    x, y, z = (v.detach().float() for v in (train_x, train_y, dev_x))
    if (
        x.ndim != 3
        or y.shape != (len(x),)
        or x.shape[1:] != z.shape[1:]
        or min(len(x), len(z)) < 1
        or any(v.device != x.device or not torch.isfinite(v).all() for v in (x, y, z))
    ):
        raise ValueError("样本维度、设备或缺失值无效，缺失处理须按训练期登记")
    blend = x.new_ones(len(names)) if weights is None else x.new_tensor(weights)
    if blend.shape != (len(names),) or not torch.isfinite(blend).all() or blend.min() < 0 or blend.sum() <= 0:
        raise ValueError("组合须给出逐模型非负权重且总权重为正")
    if out is not None:
        out = Path(out)
        if ".." in out.parts or not out.name:
            raise ValueError("模型输出请使用不含上级跳转的新目录")
        _plain_directory(out.absolute().parent, create=True)
        out.mkdir(exist_ok=False)
    results = {}
    for name in names:
        torch.manual_seed(seed)
        net = DailyRegressor(name, x.shape[1], x.shape[2], scales=scales).to(x.device)
        net.center.copy_(x.mean((0, 1)))
        net.scale.copy_(x.std((0, 1), unbiased=False).clamp_min(1e-6))
        optimizer = torch.optim.AdamW(net.parameters(), lr=0.001)
        for _ in range(epochs):
            for a, b in zip(x.split(batch_size), y.split(batch_size), strict=True):
                optimizer.zero_grad()
                loss = F.mse_loss(net(a), b)
                if not torch.isfinite(loss):
                    raise ValueError(f"{name} 训练损失非法")
                loss.backward()
                optimizer.step()
        net.eval()
        with torch.inference_mode():
            results[name] = torch.cat([net(chunk) for chunk in z.split(batch_size)])
        if not torch.isfinite(results[name]).all():
            raise ValueError(f"{name} 预测非法")
        if out is not None:
            save_torch_fold(
                out / f"{name}.pt", state_dict=net.state_dict(), arch_config=net.config, seed=seed
            )
    results["ensemble"] = (blend / blend.sum()) @ torch.stack(list(results.values()))
    return results
