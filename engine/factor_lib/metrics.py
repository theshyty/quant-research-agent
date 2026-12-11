"""真实截面的四维体检、共同股票精确秩相关和自动分桶。"""

import math

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform
from scipy.stats import rankdata
import torch

from engine.formula.ops import percentile_rank


HORIZONS = (1, 3, 5, 10, 20)
ACTIVE, WATCH, DORMANT = "🟢 在役核心", "🟡 衰减观察", "🔴 休眠归档"
ALPHA_TRACK_A = "alpha_track_a_all_weather"
ALPHA_TRACK_B = "alpha_track_b_conditional_regime"
CONDITIONAL_BUCKET = "条件周期-状态门控"
INDEPENDENT_CORE_REASONS = {
    ("risk_control", "risk_control_core"): "经终审批准的独立风险核心，按排雷用途评估",
    ("crowding", "crowding_core"): "经终审批准的独立拥挤核心，按尾部排雷用途评估",
    ("alpha_rank", ALPHA_TRACK_A): "经终审批准的全天候选股核心",
    ("alpha_rank", ALPHA_TRACK_B): "经终审批准的条件周期核心，按登记体制启用",
}
MIN_STOCKS = 100


def finite_mean(values):
    values = np.asarray(values)
    valid = values[np.isfinite(values)]
    return float(valid.mean()) if len(valid) else None


def series_stats(values, horizon=5):
    """日度IR采用√252；t值另对H日标签重叠做Newey–West修正。"""
    values = np.asarray(values, dtype=float)
    keep = np.isfinite(values)
    n = int(keep.sum())
    if n < 2:
        return {"mean": finite_mean(values), "ir": None, "tstat": None, "n": n}
    mean = float(values[keep].mean())
    sd = float(values[keep].std(ddof=1))
    centered = np.where(keep, values - mean, 0)
    variance = float(np.sum(centered * centered) / n)
    for lag in range(1, min(horizon, len(values))):
        variance += 2 * (1 - lag / horizon) * float(np.sum(centered[lag:] * centered[:-lag]) / n)
    return {"mean": mean, "ir": mean / sd * math.sqrt(252) if sd > 1e-12 else None,
            "tstat": mean / math.sqrt(variance / n) if variance > 1e-18 else None, "n": n}


def pearson_rows(x, y, minimum=MIN_STOCKS):
    """忽略配对缺失；零方差留空，不把常数因子伪装成零相关。"""
    known = torch.isfinite(x) & torch.isfinite(y)
    n = known.sum(-1)
    x0, y0 = torch.where(known, x, 0).double(), torch.where(known, y, 0).double()
    sx, sy = x0.sum(-1), y0.sum(-1)
    covariance = (x0 * y0).sum(-1) - sx * sy / n.clamp_min(1)
    vx = x0.square().sum(-1) - sx.square() / n.clamp_min(1)
    vy = y0.square().sum(-1) - sy.square() / n.clamp_min(1)
    correlation = covariance / (vx.clamp_min(0) * vy.clamp_min(0)).sqrt()
    return torch.where((n >= minimum) & (vx > 1e-15) & (vy > 1e-15), correlation.clamp(-1, 1), torch.nan)


def paired_rank_ic(x, y):
    shared = torch.isfinite(x) & torch.isfinite(y)
    return pearson_rows(percentile_rank(torch.where(shared, x, torch.nan)),
                        percentile_rank(torch.where(shared, y, torch.nan)))


def groups_on_signal(score):
    """每组尽量等人数。并列值只按证券轴稳定排序，不使用未来收益打破并列。"""
    order = torch.argsort(score, dim=-1, stable=True)
    count = torch.isfinite(score).sum(-1, keepdim=True)
    position = torch.arange(score.shape[-1], device=score.device)[None, :]
    sorted_groups = torch.div(position * 10, count.clamp_min(1), rounding_mode="floor").clamp_max(9)
    groups = torch.zeros_like(order).scatter(-1, order, sorted_groups.expand_as(order))
    return groups


def group_returns(groups, label, score):
    shared = torch.isfinite(label) & torch.isfinite(score)
    sums = torch.zeros((len(label), 10), device=label.device, dtype=torch.float64)
    counts = torch.zeros_like(sums)
    sums.scatter_add_(1, groups, torch.where(shared, label, 0).double())
    counts.scatter_add_(1, groups, shared.double())
    return torch.where(counts > 0, sums / counts, torch.nan).cpu().numpy(), counts.cpu().numpy()


def normalized_returns(groups, benchmark, horizon):
    """H日重叠队列用1/H折算，不重复把完整H日收益逐日复利。"""
    g1, g10 = groups[:, 0], groups[:, -1]
    valid = np.isfinite(g10) & np.isfinite(benchmark)
    excess_log = np.full(len(g10), np.nan)
    excess_log[valid] = np.log1p(g10[valid]) - np.log1p(benchmark[valid])
    excess = excess_log[valid]
    ann = float(np.expm1(excess.mean() * 252 / horizon)) if len(excess) else None
    sharpe = (float(excess.mean() / excess.std(ddof=1) * math.sqrt(252 / horizon))
              if len(excess) > 1 and excess.std(ddof=1) > 1e-12 else None)
    long = np.log1p(g10[np.isfinite(g10)])
    spread = g10 - g1
    return {"g10_ann_excess_h00852": ann, "g10_excess_sharpe": sharpe,
            "g10_ann_return": float(np.expm1(long.mean() * 252 / horizon)) if len(long) else None,
            "excess_log": excess_log, "spread": spread}


class Examiner:
    def __init__(self, panel, benchmark, *, signal_end=None, evaluation_mask=None, include_styles=True):
        all_dates = np.asarray(panel["close"].index, dtype=str)
        n_signals = len(all_dates) if signal_end is None else np.searchsorted(all_dates, signal_end, side="right")
        self.dates = all_dates[:n_signals]
        evaluate = np.ones(n_signals, dtype=bool) if evaluation_mask is None else np.asarray(evaluation_mask, dtype=bool)
        if not n_signals or evaluate.shape != (n_signals,):
            raise ValueError("信号截止日或评价掩码与行情日期轴不符")
        self.months = np.asarray([day[:7] for day in self.dates])
        self.all_months = sorted(set(self.months))
        self.full_month = str(pd.Period(self.dates[-1], freq="M") - 1)
        self.recent12 = (self.months >= str(pd.Period(self.full_month, freq="M") - 11)) & (self.months <= self.full_month)
        self.recent6 = (self.months >= str(pd.Period(self.full_month, freq="M") - 5)) & (self.months <= self.full_month)
        close, upper, lower = [panel[n].to_numpy() for n in ("close", "limit_up", "limit_down")]
        self.eligible_np = (panel["eligible"].to_numpy() & np.isfinite(upper) & np.isfinite(lower)
                            & (close < upper - .005) & (close > lower + .005))[:n_signals]
        self.eligible = torch.as_tensor(self.eligible_np, device="cuda")
        self.denominator = self.eligible_np.sum(1)
        entry = (panel["traded"].to_numpy() & (panel["is_st"].to_numpy() == 0)
                 & ~panel["action_blocked"].to_numpy() & (close < upper - .005) & (close > lower + .005))
        price = panel["adj_close"].to_numpy(dtype=np.float64)
        blocked = np.cumsum(panel["action_blocked"].to_numpy(), axis=0, dtype=np.int32)
        self.labels, self.benchmarks, self.mature = {}, {}, {}
        benchmark_prices = benchmark.to_numpy()
        for horizon in HORIZONS:
            positions = np.flatnonzero(evaluate & (np.arange(n_signals) + horizon + 1 < len(price)))
            enter, exit_ = positions + 1, positions + horizon + 1
            label = np.full((n_signals, price.shape[1]), np.nan)
            # 固定持有期只为评价掩码内已成熟的日期计算，跨界日保持缺失。
            for left in range(0, len(positions), 64):
                row = slice(left, left + 64)
                idx, bought, sold = positions[row], enter[row], exit_[row]
                start, end = price[bought], price[sold]
                valid = (entry[bought] & np.isfinite(start) & (start > 0) & np.isfinite(end) & (end > 0)
                         & (blocked[sold] == blocked[idx]))
                ratio = np.full_like(start, np.nan)
                np.divide(end, start, out=ratio, where=valid)
                label[idx] = ratio - 1
            self.labels[horizon] = torch.as_tensor(label, device="cuda")
            bm = np.full(n_signals, np.nan)
            bm[positions] = benchmark_prices[exit_] / benchmark_prices[enter] - 1
            self.benchmarks[horizon] = bm
            self.mature[horizon] = np.isfinite(bm)
        if include_styles:
            cap = np.log(panel["circulation_market_cap"].iloc[:n_signals].where(lambda frame: frame.gt(0)))
            turnover = panel["turnover_rate"].iloc[:n_signals].rolling(20, min_periods=20).mean()
            vol = panel["adj_close"].iloc[:n_signals].pct_change(fill_method=None).rolling(20, min_periods=20).std()
            self.styles = {key: torch.as_tensor(np.array(value.to_numpy(), copy=True), device="cuda")
                           for key, value in (("log_float_cap", cap), ("turnover20", turnover), ("volatility20", vol))}

    def rank_score(self, raw):
        if not raw.flags.writeable:
            raw = raw.copy()
        score = torch.as_tensor(raw, device="cuda")
        score = torch.where(self.eligible & torch.isfinite(score), score, torch.nan)
        return score, percentile_rank(score)

    def residual(self, ranks, seed_ranks, seed_ids, factor_id):
        """对原始核心种子做截面秩OLS；种子自身留一，避免恒等投影。"""
        positions = [j for j, fid in enumerate(seed_ids) if fid != factor_id]
        residual = torch.full_like(ranks, torch.nan)
        for start in range(0, len(ranks), 48):
            x = torch.as_tensor(seed_ranks[positions, start:start + 48], device="cuda").permute(1, 2, 0).double()
            target = ranks[start:start + 48].double()
            shared = torch.isfinite(target) & torch.isfinite(x).all(-1)
            design = torch.cat((torch.ones_like(x[..., :1]), x), -1)
            design = torch.where(shared[..., None], design, 0)
            target0 = torch.where(shared, target, 0)
            gram = design.transpose(1, 2) @ design
            beta = torch.linalg.pinv(gram, rtol=1e-10) @ (design.transpose(1, 2) @ target0[..., None])
            error = target - (design @ beta)[..., 0]
            error = torch.where(shared & (shared.sum(-1, keepdim=True) >= MIN_STOCKS), error, torch.nan)
            residual[start:start + len(error)] = error.float()
        return paired_rank_ic(residual, self.labels[5]).cpu().numpy()

    def examine(self, spec, score, ranks, seed_ranks, seed_ids):
        factor_id = spec["factor_id"]
        groups = groups_on_signal(score)
        signal_count = torch.isfinite(score).sum(-1).cpu().numpy()
        coverage = np.divide(signal_count, self.denominator, out=np.full(len(score), np.nan), where=self.denominator > 0)
        horizon_rows = []
        main = None
        for horizon, label in self.labels.items():
            ic = pearson_rows(score, label).cpu().numpy()
            rank_ic = paired_rank_ic(score, label).cpu().numpy()
            returns, group_counts = group_returns(groups, label, score)
            summary = normalized_returns(returns, self.benchmarks[horizon], horizon)
            info = series_stats(rank_ic, horizon)
            horizon_rows.append({"factor_id": factor_id, "horizon": horizon, "rank_ic": info["mean"],
                                 "rank_ic_ir": info["ir"], "ic_tstat": series_stats(ic, horizon)["tstat"],
                                 "rank_ic_ir_overlap_adjusted": info["ir"] / math.sqrt(horizon) if info["ir"] is not None else None,
                                 "g10_excess_h00852": summary["g10_ann_excess_h00852"], "n_days": info["n"]})
            if horizon == 5:
                main = (ic, rank_ic, returns, group_counts, summary)
        ic, rank_ic, returns, group_counts, summary = main
        if np.isfinite(rank_ic).sum() < 100:
            raise ValueError(f"{factor_id}不足100个可评价交易日，不得以空表入库")
        s_ic, s_rank = series_stats(ic), series_stats(rank_ic)
        recent12, recent6 = series_stats(rank_ic[self.recent12]), series_stats(rank_ic[self.recent6])
        residual_ic = self.residual(ranks, seed_ranks, seed_ids, factor_id)
        resid = series_stats(residual_ic)
        style = {f"style_corr_{key}": finite_mean(paired_rank_ic(score, value).cpu().numpy())
                 for key, value in self.styles.items()}
        autocorr = paired_rank_ic(ranks[1:], ranks[:-1]).cpu().numpy()
        group_means = [finite_mean(returns[:, i]) for i in range(10)]
        # NumPy/SciPy的2D BLAS在此Windows GPU环境有DLL冲突；十组秩相关直接逐元素求和。
        group_ranks = rankdata(group_means) - 5.5
        order_ranks = np.arange(1, 11) - 5.5
        monotonicity = float(np.sum(group_ranks * order_ranks) / np.sqrt(np.sum(group_ranks ** 2) * np.sum(order_ranks ** 2)))
        same = np.isfinite(returns[:, 0]) & np.isfinite(returns[:, -1]) & np.isfinite(self.benchmarks[5])
        ls_mean = float(np.mean(returns[same, -1] - returns[same, 0])) if same.any() else 0
        long_share = float(np.mean(returns[same, -1] - self.benchmarks[5][same]) / ls_mean) if ls_mean > 1e-12 else None
        paired_count = group_counts.sum(1)
        monthly, yearly = [], []
        cumulative_rank_ic = np.nancumsum(rank_ic)
        for month in self.all_months:
            select = self.months == month
            r = series_stats(rank_ic[select])
            m_ic = series_stats(ic[select])
            top = returns[select, -1]
            xs = summary["excess_log"][select]
            spread = summary["spread"][select]
            daily_coverage = np.divide(paired_count[select], self.denominator[select],
                                       out=np.full(select.sum(), np.nan), where=self.denominator[select] > 0)
            monthly.append({"factor_id": factor_id, "month": month, "rank_ic": r["mean"], "ic": m_ic["mean"],
                            "ic_ir_ann": m_ic["ir"], "rank_ic_ir_ann": r["ir"],
                            "g10_ret": self.compound(top, 5), "g10_excess_h00852": self.compound_log(xs, 5),
                            "ls_ret": self.compound(spread, 5), "coverage": finite_mean(daily_coverage),
                            "n_days": r["n"], "cumulative_rank_ic": float(cumulative_rank_ic[np.flatnonzero(select)[-1]]) if r["n"] else None,
                            "n_sessions": int(select.sum()),
                            "n_mature_label_sessions": int(np.sum(select & (np.arange(len(ic)) < len(ic) - 6))),
                            "is_complete_month": month <= self.full_month,
                            "missing_reason": "" if r["n"] else ("标签未到期" if month > self.full_month else "形成期暖机或共同样本不足")})
        for year in sorted({d[:4] for d in self.dates}):
            select = np.char.startswith(self.dates, year)
            stats = series_stats(rank_ic[select])
            yearly.append({"factor_id": factor_id, "year": year, "rank_ic": stats["mean"], "rank_ic_ir": stats["ir"],
                           "g10_excess_h00852": self.compound_log(summary["excess_log"][select], 5),
                           "n_days": stats["n"]})
        full_monthly = [m for m in monthly if m["is_complete_month"] and m["rank_ic"] is not None]
        best = max(horizon_rows, key=lambda r: r["rank_ic_ir_overlap_adjusted"] if r["rank_ic_ir_overlap_adjusted"] is not None else -1e9)
        half_life, censored = self.half_life(horizon_rows)
        recent_months = [m for m in full_monthly if str(pd.Period(self.full_month, freq="M") - 11) <= m["month"] <= self.full_month]
        recent_win = np.mean([m["rank_ic"] > 0 for m in recent_months]) if recent_months else 0
        row = dict(spec)
        row.update({"ic_mean": s_ic["mean"], "rank_ic_mean": s_rank["mean"], "ic_ir": s_ic["ir"],
                    "rank_ic_ir": s_rank["ir"], "ic_tstat": s_ic["tstat"], "rank_ic_tstat": s_rank["tstat"],
                    "monthly_ic_win_rate": float(np.mean([m["rank_ic"] > 0 for m in full_monthly])),
                    "recent_12m_rank_ic": recent12["mean"], "recent_12m_rank_ic_ir": recent12["ir"],
                    "recent_6m_rank_ic": recent6["mean"], "recent_12m_month_win_rate": float(recent_win),
                    "g10_ann_excess_h00852": summary["g10_ann_excess_h00852"],
                    "g10_excess_sharpe": summary["g10_excess_sharpe"], "g10_ann_return": summary["g10_ann_return"],
                    "group_monotonicity": monotonicity, "long_side_share": long_share,
                    "group_mean_returns": group_means, "best_horizon": best["horizon"], "half_life_days": half_life,
                    "half_life_right_censored": censored, "autocorr_1d": finite_mean(autocorr),
                    "avg_coverage": finite_mean(coverage), "orth_resid_rank_ic": resid["mean"],
                    "orth_resid_rank_ic_ir": resid["ir"], "orthogonal_seed_ids": [f for f in seed_ids if f != factor_id],
                    "n_days": s_rank["n"], "monthly_valid_count": len(full_monthly),
                    "recent_12m_g10_excess": self.compound_log(summary["excess_log"][self.recent12], 5),
                    "group_g10_label_coverage": float(group_counts[:, -1].sum() / max(1, np.sum(signal_count / 10))),
                    "first_valid_signal_date": str(self.dates[np.flatnonzero(signal_count >= MIN_STOCKS)[0]]),
                    **style})
        return row, monthly, horizon_rows, yearly

    @staticmethod
    def compound(values, horizon):
        values = np.asarray(values)
        values = values[np.isfinite(values) & (values > -1)]
        return float(np.expm1(np.log1p(values).sum() / horizon)) if len(values) else None

    @staticmethod
    def compound_log(values, horizon):
        values = np.asarray(values)
        values = values[np.isfinite(values)]
        return float(np.expm1(values.sum() / horizon)) if len(values) else None

    @staticmethod
    def half_life(rows):
        values = np.asarray([r["rank_ic"] if r["rank_ic"] is not None else np.nan for r in rows])
        peak = int(np.nanargmax(values))
        if values[peak] <= 0:
            return None, False
        for j in range(peak + 1, len(values)):
            if np.isfinite(values[j]) and values[j] <= .5 * values[peak]:
                left, right = values[j - 1], values[j]
                width = HORIZONS[j] - HORIZONS[j - 1]
                return float(HORIZONS[j - 1] + width * (left - .5 * values[peak]) / (left - right)), False
        return float(HORIZONS[-1]), True


def _sorted_rank_layout(ranks):
    """每个因子每天只排序一次；为共同样本重排秩保留并列块边界。"""
    ordered, indices = ranks.sort(dim=-1)
    size = ranks.shape[-1]
    positions = torch.arange(size, device=ranks.device, dtype=torch.int64)
    finite = torch.isfinite(ordered)
    different = (ordered[..., 1:] != ordered[..., :-1]) | ~finite[..., 1:]
    edge = torch.ones_like(finite[..., :1])
    left = torch.where(torch.cat((edge, different), -1), positions, 0).cummax(-1).values
    ends = torch.where(torch.cat((different, edge), -1), positions, size - 1)
    right = ends.flip((-1,)).cummin(-1).values.flip((-1,))
    return indices, left, right


def _subset_rank(shared, indices, left, right):
    selected = shared.gather(-1, indices)
    cumulative = selected.cumsum(-1, dtype=torch.int32)
    before = torch.nn.functional.pad(cumulative[..., :-1], (1, 0))
    sorted_rank = (cumulative.gather(-1, right) + before.gather(-1, left) + 1).float() * .5
    ranks = torch.zeros_like(sorted_rank).scatter_(-1, indices, sorted_rank)
    return torch.where(shared, ranks, torch.nan)


def daily_correlation_matrix(rank_panels, pairs=None):
    """每对因子的共同股票重新排秩，再对每日精确Spearman等权平均。"""
    factors, days, _ = rank_panels.shape
    if pairs is None:
        pairs = [(i, j) for i in range(factors) for j in range(i + 1, factors)]
    sums, counts = np.zeros((factors, factors)), np.zeros((factors, factors), dtype=np.int32)
    for first_day in range(0, days, 12):
        block = torch.as_tensor(rank_panels[:, first_day:first_day + 12], device="cuda")
        layout = _sorted_rank_layout(block)
        for offset in range(0, len(pairs), 96):
            chunk = pairs[offset:offset + 96]
            a = torch.tensor([p[0] for p in chunk], device="cuda")
            b = torch.tensor([p[1] for p in chunk], device="cuda")
            shared = torch.isfinite(block[a]) & torch.isfinite(block[b])
            # 已有排序上的共同股票累计计数，保留并列秩；省去每一对的重复排序。
            rx = _subset_rank(shared, *(value[a] for value in layout))
            ry = _subset_rank(shared, *(value[b] for value in layout))
            corr = pearson_rows(rx, ry).cpu().numpy()
            for k, (i, j) in enumerate(chunk):
                good = np.isfinite(corr[k])
                sums[i, j] += corr[k, good].sum()
                counts[i, j] += good.sum()
        if first_day % 120 == 0 or first_day + 12 >= days:
            print(f"精确逐日相关 {min(first_day + 12, days)}/{days}", flush=True)
    matrix = np.divide(sums, counts, out=np.full_like(sums, np.nan), where=counts > 0)
    for i, j in pairs:
        matrix[j, i], counts[j, i] = matrix[i, j], counts[i, j]
    np.fill_diagonal(matrix, 1)
    return matrix, counts


def composite_scores(rows):
    frame = pd.DataFrame(rows)
    ranks = frame[["g10_ann_excess_h00852", "rank_ic_ir", "recent_12m_rank_ic_ir"]].rank(pct=True).fillna(0)
    return (ranks * [.45, .35, .20]).sum(axis=1)


def strategy_bucket_for(row):
    tier = row.get("admission_tier")
    if tier == ALPHA_TRACK_B:
        return CONDITIONAL_BUCKET
    if tier in ("risk_control_core", "crowding_core"):
        return "辅助-风控择时"
    if row["rank_ic_mean"] <= 0 or row["half_life_days"] is None:
        return "辅助-风控择时"
    horizon = row["best_horizon"]
    return "选股-短线(H1-H3)" if horizon <= 3 else "选股-中短(H5-H10)" if horizon <= 10 else "选股-中频(H20)"


def classify_and_cluster(rows, matrix):
    for row in rows:
        # 终审的独立核心沿用专项准入，通用选股体检仅用于其余因子。
        approval = INDEPENDENT_CORE_REASONS.get((row.get("factor_category"), row.get("admission_tier")))
        if approval:
            row.update(lifecycle_status=ACTIVE, lifecycle_reason=approval, strategy_bucket=strategy_bucket_for(row))
            continue
        ir = row["rank_ic_ir"] or 0
        excess = row["g10_ann_excess_h00852"] or 0
        recent = row["recent_12m_rank_ic"]
        recent6 = row["recent_6m_rank_ic"]
        historical = ir >= .5 and excess > 0
        persistent = recent is None or (recent < 0 and row["recent_12m_month_win_rate"] <= .25)
        decline = (recent is not None and recent6 is not None and row["rank_ic_mean"] > 0
                   and recent < .5 * row["rank_ic_mean"] and recent6 < .5 * row["rank_ic_mean"])
        if not historical or persistent:
            row["lifecycle_status"] = DORMANT
            row["lifecycle_reason"] = "全期IR不足0.5或多头无超额" if not historical else "近12月持续失效"
        elif recent < 0 or recent6 is None or recent6 < 0 or decline:
            row["lifecycle_status"] = WATCH
            row["lifecycle_reason"] = "近6–12月转负或均低于历史水平一半"
        else:
            row["lifecycle_status"] = ACTIVE
            row["lifecycle_reason"] = "全期IR≥0.5、多头超额为正、近期未明显反转"
        row["strategy_bucket"] = strategy_bucket_for(row)
    scores = composite_scores(rows)
    for i, row in enumerate(rows):
        row["composite_score"] = float(scores.iloc[i])
        row["is_cluster_rep"] = False

    def priority(i):
        return -rows[i]["composite_score"], rows[i]["factor_id"]

    distance = 1 - np.abs(np.nan_to_num(matrix, nan=0))
    np.fill_diagonal(distance, 0)
    labels = fcluster(linkage(squareform(distance, checks=False), method="complete"), .30, criterion="distance") if len(rows) > 1 else np.ones(1, dtype=int)
    groups = sorted(set(labels), key=lambda k: min(rows[i]["factor_id"] for i in np.flatnonzero(labels == k)))
    clusters = []
    for group_index, label in enumerate(groups, 1):
        positions = np.flatnonzero(labels == label)
        cid = f"C{group_index:03d}"
        ordered = sorted(positions, key=priority)
        representatives = ordered[:1]
        rep = representatives[0]
        for i in positions:
            rows[i]["cluster_id"] = cid
        rows[rep]["is_cluster_rep"] = True

        # 每类最多保留一个在役核心。跨品类非代表还须和代表严格低于 0.85。
        categories = {rows[rep].get("factor_category") or "alpha_rank"}
        for i in ordered[1:]:
            row = rows[i]
            if row["lifecycle_status"] != ACTIVE:
                continue
            category = row.get("factor_category") or "alpha_rank"
            similarity = abs(matrix[i, rep])
            if category not in categories and similarity < .85:
                categories.add(category)
                continue
            row.update(lifecycle_status=DORMANT, lifecycle_reason=(
                f"方案B同簇去重归档（代表：{rows[rep]['factor_id']}，|ρ|={similarity:.6f}）"
            ))
        within = [abs(matrix[i, j]) for i in positions for j in positions if i < j]
        clusters.append({"cluster_id": cid, "n_members": len(positions),
                         "members": [rows[i]["factor_id"] for i in positions],
                         "representatives": [rows[i]["factor_id"] for i in representatives],
                         "mean_abs_corr": float(np.mean(within)) if within else 1.0,
                         "min_abs_corr": float(np.min(within)) if within else 1.0})
    # 完全连接聚类允许高相关边跨簇。得分高的先保留，后续逐一与已保留核心比对。
    active = []
    for i in sorted((i for i, row in enumerate(rows) if row["lifecycle_status"] == ACTIVE), key=priority):
        conflict = next((j for j in active if abs(matrix[i, j]) >= .85), None)
        if conflict is None:
            active.append(i)
            continue
        scope = "跨簇" if rows[i]["cluster_id"] != rows[conflict]["cluster_id"] else "同簇"
        rows[i].update(lifecycle_status=DORMANT, lifecycle_reason=(
            f"方案B{scope}高共线归档（保留：{rows[conflict]['factor_id']}，|ρ|={abs(matrix[i, conflict]):.6f}）"
        ))

    for i, row in enumerate(rows):
        others = [j for j in active if j != i and np.isfinite(matrix[i, j])]
        closest = max(others, key=lambda j: abs(matrix[i, j])) if others else None
        row["max_corr_with_core"] = float(abs(matrix[i, closest])) if closest is not None else None
        row["closest_core_factor_id"] = rows[closest]["factor_id"] if closest is not None else None
    return clusters


def select_pool(rows, matrix, bucket="all", max_corr=.50, status="active", top_k=30):
    status_name = {"active": ACTIVE, "watch": WATCH, "dormant": DORMANT, "all": None}[status]
    candidates = [i for i, r in enumerate(rows) if (status_name is None or r["lifecycle_status"] == status_name)
                  and (bucket == "all" or r["strategy_bucket"] == bucket) and r["is_cluster_rep"]
                  and (r.get("admission_tier") != ALPHA_TRACK_B or bucket == CONDITIONAL_BUCKET)]
    candidates.sort(key=lambda i: (-rows[i]["composite_score"], rows[i]["factor_id"]))
    selected, counts = [], {}
    for i in candidates:
        cluster = rows[i]["cluster_id"]
        if counts.get(cluster, 0) >= 1:
            continue
        if any(not np.isfinite(matrix[i, j]) or abs(matrix[i, j]) >= max_corr for j in selected):
            continue
        selected.append(i)
        counts[cluster] = counts.get(cluster, 0) + 1
        if len(selected) >= top_k:
            break
    weight = np.asarray([max(rows[i]["composite_score"], 1e-8) for i in selected])
    weight = weight / weight.sum() if len(weight) else weight
    output = []
    for i, w in zip(selected, weight):
        row = rows[i]
        item = {key: row[key] for key in ("factor_id", "cn_name", "direction", "strategy_bucket", "cluster_id",
                                         "rank_ic_ir", "g10_ann_excess_h00852", "recent_12m_rank_ic", "formula", "tags")}
        item.update(suggested_weight=float(w), recommended_lane="线性底仓 / 浅树GBDT",
                    score_normalization="按direction对齐后，逐日截面秩转[-1,1]")
        if row.get("admission_tier") == ALPHA_TRACK_B:
            item.update({key: row[key] for key in ("admission_tier", "applicable_regime", "off_behavior")})
            item["recommended_lane"] = "指定体制 ON 时启用"
        output.append(item)
    return output
