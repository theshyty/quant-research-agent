"""CPU development scoring from a user-supplied, already truncated signal table."""

import argparse
from contextlib import closing
from hashlib import file_digest
import json
from pathlib import Path

from ..signals.structure import inspect_formula
from ..validation.registry import at_fold, digest, formula_token, connect_registry, record_uses, record_screen_completed


def load_candidate_spec(path):
    spec = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    for key in ("factor_id", "formula", "batch_id", "family_id", "factor_category"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise ValueError(f"候选缺少 {key}")
    if type(spec.get("direction")) is not int or spec["direction"] not in (-1, 1):
        raise ValueError("direction 须事前固定为 1 或 -1")
    if spec.get("factor_category") not in ("alpha_rank", "risk_control", "crowding", "market_regime"):
        raise ValueError("因子类别无效")
    inspect_formula(spec)
    return spec


def screen_candidate(spec, plan, view, input_path, registry_path, out, *, fold=1):
    """读取前登记接触，完成两段后另记完成；本入口不是 GPU 全市场快筛。"""
    from engine.factor_eval import evaluate_factor, read_input, write_result
    import pandas as pd

    profile = inspect_formula(spec)
    split = at_fold(plan, view["dates"], fold)
    if (spec["batch_id"] != plan["batch_id"] or plan.get("view_version") != view["version"]
            or plan.get("view_sha256") != view["sha256"] or spec["primary_horizon"] not in split["horizons"]):
        raise ValueError("候选、切分、期限和视图版本必须一致")
    if spec.get("train_dev_test_split") != {k: split[k] for k in ("Train", "Dev", "Test")}:
        raise ValueError("候选切分与指定折次不同")
    if plan.get("input_scope") != "precut_development":
        raise ValueError("本入口只接收事前截好的开发 CSV/Parquet；请声明 input_scope=precut_development")
    cutoff = plan.get("screen_date", split["Dev"][1])
    if cutoff not in view["dates"] or not split["Dev"][0] <= cutoff <= split["Dev"][1]:
        raise ValueError("screen_date 不在本折开发段")
    out = Path(out)
    if out.exists():
        raise FileExistsError("评分目录已存在，请使用新目录")
    h = spec["primary_horizon"]
    groups = plan.get("groups", 3)
    token = formula_token(spec)
    policy = plan.get("screen_policy")
    route = None
    if isinstance(policy, dict) and "route" in policy:
        from .routes import screen_policy, screen_metrics, route_decision
        route = screen_policy(policy)
    with closing(connect_registry(registry_path)) as db:
        record_uses(db, [dict(batch=plan["batch_id"], role=f"screen_{fold}", start=split["Train"][0], end=cutoff,
                             factor=spec["factor_id"], family=spec["family_id"], formula=token,
                             source=view["version"], evidence=digest(plan))])
        table = read_input(input_path)
        with Path(input_path).open("rb") as input_stream:
            input_hash = file_digest(input_stream, "sha256").hexdigest()
        dates = pd.to_datetime(table["signal_date"], format="%Y-%m-%d", errors="raise")
        actual = sorted(set(dates.dt.strftime("%Y-%m-%d")))
        expected = [day for day in view["dates"] if split["Train"][0] <= day <= cutoff]
        if actual != expected:
            raise ValueError("输入须为完整的预截开发日历，不能含测试日期、缺日或其他窗口；接触记录已保留")
        out.mkdir(parents=True, exist_ok=False)
        result = dict(batch_id=plan["batch_id"], factor_id=spec["factor_id"], family=spec["family_id"],
                      formula_sha256=token, plan_sha256=digest(plan), fold=fold, horizon=h,
                      factor_category=spec["factor_category"], screen_date=cutoff, evidence="development_only",
                      engine="cpu_supplied_scores", input_scope="precut_development", passed=None, distance=None,
                      input_sha256=input_hash,
                      limitations=["提供方自算分数与成熟标签；不认证 PIT、公式执行或原始数据截取。",
                                   "只作分段诊断；未提供正交残差、全库相关、正式基准与准入证据。"])
        for part in ("Train", "Dev"):
            start, end = split[part]
            if part == "Dev":
                end = cutoff
            last_signal = view["dates"].index(end) - h - 1
            if last_signal < view["dates"].index(start):
                raise ValueError(f"{part} 没有段内成熟标签")
            frame = table.loc[(dates >= start) & (dates <= end)].copy()
            local_dates = dates.loc[frame.index]
            frame.loc[local_dates > view["dates"][last_signal], "label"] = None
            evaluated = evaluate_factor(frame, horizon=h, direction=spec["direction"], groups=groups)
            evaluated.summary.update(data_origin="supplied_development_scores", synthetic=bool(spec.get("synthetic")))
            write_result(evaluated, out / part.lower())
            result[part] = dict(start=start, end=end, primary={"H": h, "rank_ic": evaluated.summary["ic"]["mean"]},
                                summary=evaluated.summary, mature_signal_end=view["dates"][last_signal])
        # A caller may freeze a simple diagnostic policy. It does not stand in for the full research screen.
        result["information"] = {k: v for k, v in profile.items() if k.startswith("information_")}
        if route is not None:
            metrics = screen_metrics(frame, evaluated.daily_ic, h, spec["direction"], route)
            metrics["rank_ic"] = result["Dev"]["primary"]["rank_ic"]
            result.update(diagnostic_policy=route, route_metrics=metrics)
            if spec["factor_category"] == "alpha_rank":
                result["passed"], result["distance"], result["route_reason"] = route_decision(metrics, route)
            else:
                result["route_reason"] = "专项用途另交风险、拥挤或状态证据，不按选股超额判胜"
        elif policy is not None:
            if not isinstance(policy, dict) or set(policy) != {"metric", "minimum"} or policy["metric"] != "rank_ic":
                raise ValueError("请选择已登记的 route 或 rank_ic minimum")
            threshold = policy["minimum"]
            if type(threshold) not in (int, float) or not -1 <= threshold <= 1:
                raise ValueError("rank_ic minimum 须为 [-1,1] 内有限数")
            value = result["Dev"]["primary"]["rank_ic"]
            if value is not None:
                result.update(passed=value >= threshold, distance=abs(value - threshold))
            result["diagnostic_policy"] = policy
        content = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        with (out / "screen.json").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content + "\n")
        record_screen_completed(db, result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("spec", "plan", "view", "input", "registry", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--fold", type=int, required=True)
    args = parser.parse_args(argv)
    read = lambda path: json.loads(path.read_text(encoding="utf-8-sig"))
    result = screen_candidate(load_candidate_spec(args.spec), read(args.plan), read(args.view), args.input,
                              args.registry, args.out, fold=args.fold)
    print(json.dumps({"factor_id": result["factor_id"], "completed": True,
                      "diagnostic_passed": result["passed"], "formal_admission": False}, ensure_ascii=False))
    return 0
