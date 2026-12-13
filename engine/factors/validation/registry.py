"""v9 因子验证。按真实交易日展开书面切分，登记跨轮使用及前向观察。"""

import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

HORIZONS = (1, 3, 5, 10, 20, 40, 60, 120)


def stable_json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(data):
    return sha256(stable_json(data).encode("utf-8")).hexdigest()


def formula_token(spec):
    """别名不改变实现指纹，方向、方言或实现发生变化即为另一条表达。"""
    return digest([spec.get("backend", "classic"), spec["formula"], spec["direction"],
                   spec.get("implementation_sha256"), spec.get("formula_dialect")])


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期须为 YYYY-MM-DD")
    return value


def _positive(value):
    if type(value) is not int or value <= 0:
        raise ValueError("窗口和样本数须为正整数交易日")
    return value


def _require(data, keys):
    if not isinstance(data, dict) or any(not data.get(k) for k in keys):
        raise ValueError(f"登记缺少必要信息 {list(keys)}")


def _authority(plan):
    _require(plan, ("batch_id", "decision_id", "owner"))
    roles = plan.get("roles", {})
    if (not isinstance(roles, dict) or not all(isinstance(roles.get(k), str) and roles[k].strip()
             for k in ("decision_maker", "executor", "reviewer")) or plan["owner"] != roles["decision_maker"]
            or not all(isinstance(plan[k], str) and plan[k].strip() for k in ("batch_id", "decision_id"))):
        raise ValueError("须配置三类角色、由决策者锁定切分并提供决定编号")


def validate_split(split, dates, max_h):
    """隔离按日历位置计，末端没有完整 T+1+H 的信号不得贡献收益。"""
    _positive(max_h)
    _require(split, ("Train", "Dev", "Test"))
    index = {d: i for i, d in enumerate(dates)}
    if len(index) != len(dates) or sorted(index) != list(dates):
        raise ValueError("交易日历重复或乱序")
    out = {}
    last = None
    for part in ("Train", "Dev", "Test"):
        bounds = split[part]
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError(f"{part} 须有起止交易日")
        start, end = map(_day, bounds)
        if start not in index or end not in index or index[end] - index[start] < max_h + 1:
            raise ValueError(f"{part} 超出视图、顺序错误或无成熟标签")
        if last is not None and index[start] - last - 1 < max_h:
            raise ValueError("相邻区间重叠或隔离不足最大 H")
        last = index[end]
        out[part] = [start, end]
    return out


def expand_folds(plan, dates):
    """只展开已明确指定的日期或长度。末端不足一折时不临时缩短测试。"""
    _authority(plan)
    horizons = plan.get("horizons", list(HORIZONS[:5]))
    if not isinstance(horizons, list) or not horizons or any(
            type(h) is not int or h not in HORIZONS for h in horizons) or len(set(horizons)) != len(horizons):
        raise ValueError("评价期限只能取 H1、H3、H5、H10、H20、H40、H60、H120 的非空无重复子集")
    h = max(horizons)
    if ("folds" in plan) == ("walk_forward" in plan):
        raise ValueError("须且只能指定一份 folds 或 walk_forward")
    if "walk_forward" in plan:
        w = plan["walk_forward"]
        _require(w, ("mode", "start", "end", "train", "dev", "test", "step", "gap"))
        if w["mode"] not in ("rolling", "expanding"):
            raise ValueError("训练只支持 rolling 或 expanding")
        train, dev, test, step, gap = [_positive(w[k]) for k in ("train", "dev", "test", "step", "gap")]
        if gap < h:
            raise ValueError("滚动隔离不足最大 H")
        left, right = dates.index(w["start"]), dates.index(w["end"])
        raw = []
        for offset in range(0, right - left + 1, step):
            a = left + offset if w["mode"] == "rolling" else left
            b = left + train + offset - 1
            c = b + gap + 1
            d = c + dev - 1
            e = d + gap + 1
            f = e + test - 1
            if f > right:
                break
            raw.append({"Train": [dates[a], dates[b]], "Dev": [dates[c], dates[d]], "Test": [dates[e], dates[f]]})
    else:
        raw = plan["folds"]
    if not isinstance(raw, list) or not raw:
        raise ValueError("没有完整且可核对的测试折")
    folds, covered = [], set()
    for n, row in enumerate(raw, 1):
        split = validate_split(row, dates, h)
        if folds and split["Test"][0] <= folds[-1]["Test"][0]:
            raise ValueError("各折须按测试起点向前推进")
        days = {d for d in dates if split["Test"][0] <= d <= split["Test"][1]}
        folds.append(dict(split, fold=n, horizons=horizons, repeated_test_days=len(days & covered),
                          unique_test_days=len(days - covered), evidence="rolling_diagnostic"))
        covered.update(days)
    return folds


def at_fold(plan, dates, fold):
    folds = expand_folds(plan, dates)
    if type(fold) is not int or not 1 <= fold <= len(folds):
        raise ValueError("请显式指定有效折次，从 1 开始")
    return folds[fold - 1]


def _today():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def connect_registry(path):
    """登记与行情分离。SQLite 写锁覆盖查重及占用，失败也保留已消费的区间。"""
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=PERSIST")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS exposure (
          batch TEXT, role TEXT, start TEXT, end TEXT, factor TEXT, family TEXT, formula TEXT,
          source TEXT, evidence TEXT, PRIMARY KEY(batch, role, start, end, factor, formula, evidence));
        CREATE TABLE IF NOT EXISTS frozen (
          batch TEXT PRIMARY KEY, start TEXT, end TEXT, state TEXT, locked TEXT, config TEXT, hash TEXT);
        CREATE TABLE IF NOT EXISTS signals (
          batch TEXT, day TEXT, hash TEXT, PRIMARY KEY(batch, day));
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, batch TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, action TEXT, detail TEXT);
    """)
    return db


@contextmanager
def _write(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def _event(db, batch, action, detail):
    db.execute("INSERT INTO events(batch,action,detail) VALUES (?,?,?)", (batch, action, stable_json(detail)))


def _overlap(db, start, end):
    return db.execute("SELECT batch FROM frozen WHERE start<=? AND end>=?", (end, start)).fetchone()


def check_unsealed(db, start, end):
    """前向观察期内禁止把相同窗口载入因子开发与全库重建。"""
    if db.execute("SELECT 1 FROM frozen WHERE start<=? AND end>=? AND state IN ('locked','opened')",
                  (end, start)).fetchone():
        raise ValueError("本次读取与未揭晓的前向验证冲突")


def _insert_uses(db, rows):
    for row in rows:
        _require(row, ("batch", "role", "start", "end", "source", "evidence"))
        a, b = _day(row["start"]), _day(row["end"])
        if a > b or b > _today():
            raise ValueError("接触记录日期逆序或在未来")
        check_unsealed(db, a, b)
        db.execute("INSERT OR IGNORE INTO exposure VALUES (?,?,?,?,?,?,?,?,?)",
                   tuple(row.get(k) or "" for k in ("batch", "role", "start", "end", "factor",
                                                     "family", "formula", "source", "evidence")))


def record_uses(db, rows):
    """只记录接触事实。补录和失败重试都不具备快筛完成效力。"""
    with _write(db):
        _insert_uses(db, rows)


def record_screen_completed(db, result):
    """两段结果均可序列化后单独留痕。完成计算不等于通过或获准精验。"""
    keys = ("factor_id", "family", "formula_sha256", "plan_sha256", "fold",
            "horizon", "factor_category", "screen_date")
    _require(result, (*keys, "batch_id"))
    if not all(isinstance(result.get(k), dict) for k in ("Train", "Dev")):
        raise ValueError("快筛缺少训练或开发结果")
    event = {k: result[k] for k in keys}
    event["result_sha256"] = digest(result)
    batch = result["batch_id"]
    with _write(db):
        if not db.execute(
            "SELECT 1 FROM exposure WHERE batch=? AND role=? AND factor=? AND family=? AND formula=? "
            "AND evidence=? AND end=?",
            (batch, f"screen_{result['fold']}", result["factor_id"], result["family"],
             result["formula_sha256"], result["plan_sha256"], result["screen_date"])
        ).fetchone():
            raise ValueError("快筛结果与数据接触记录不匹配")
        _event(db, batch, "screen_complete", event)


def _events(db, batch, action):
    for row in db.execute("SELECT detail FROM events WHERE batch=? AND action=?", (batch, action)):
        yield json.loads(row[0])


def register_rolling_test(db, request, view):
    """精验前按书面批准的完整清单登记，包括后来被拒绝的候选及全部基线成员。"""
    _authority(request)
    _require(request, ("split_plan", "fold", "candidates", "baseline_members"))
    plan = request["split_plan"]
    if (plan["batch_id"] != request["batch_id"] or plan.get("view_version") != view["version"]
            or plan.get("view_sha256") != view["sha256"] or request.get("roles") != plan.get("roles")
            or request["owner"] != plan.get("owner")):
        raise ValueError("测试批准、切分与当前行情不是同一批次或版本")
    fold = at_fold(plan, view["dates"], request["fold"])
    start, end = fold["Test"]
    base = dict(batch=request["batch_id"], start=start, end=end, source=view["version"])
    if not isinstance(request["candidates"], list):
        raise ValueError("精验候选须为非空清单")
    plan_hash = digest(plan)
    completed = {(event["factor_id"], event["family"], event["formula_sha256"], event["result_sha256"])
                 for event in _events(db, base["batch"], "screen_complete")
                 if event["fold"] == request["fold"] and event["plan_sha256"] == plan_hash}
    identities = {item[:3] for item in completed}
    records, ids = [], set()
    for cand in request["candidates"]:
        _require(cand, ("factor_id", "family", "formula_sha256", "plan_sha256"))
        fid, code = cand["factor_id"], _sha(cand["formula_sha256"])
        identity = (fid, cand["family"], code)
        if (fid in ids or identity not in identities
                or "screen_sha256" in cand and (*identity, _sha(cand["screen_sha256"])) not in completed):
            raise ValueError("候选重复，或没有与开发折、假设族、实现版本匹配的快筛完成记录")
        if "periods" in cand and cand["periods"] != {k: fold[k] for k in ("Train", "Dev", "Test")}:
            raise ValueError("候选的精验日期与获准折次不符")
        ids.add(fid)
        records.append(dict(base, role="candidate_Test", factor=fid, family=cand["family"],
                            formula=code, evidence=_sha(cand["plan_sha256"])))
    members = request["baseline_members"]
    if (not isinstance(members, list) or any(not isinstance(s, str) or not s.strip() for s in members)
            or len(set(members)) != len(members) or ids.intersection(members)):
        raise ValueError("基线名单重复、无效或混入候选")
    records.extend(dict(base, role="pool_stage2", factor=fid, evidence=digest(members)) for fid in members)
    # 同一批同一折只接受一份精验清单。相同请求重试不新增暴露，冲突不能改写原件。
    with _write(db):
        for prior in _events(db, base["batch"], "rolling_test"):
            if prior["fold"] != request["fold"]:
                continue
            if digest(prior) != digest(request):
                raise ValueError("本批本折精验已经登记，不能替换候选、基线、切分或审批")
            break
        else:
            _insert_uses(db, records)
            _event(db, base["batch"], "rolling_test", request)
    return {"batch": base["batch"], "fold": request["fold"], "candidates": len(ids),
            "baseline_size": len(members), "start": start, "end": end,
            "request_sha256": digest(request), "evidence": "rolling_diagnostic"}


def _sha(value):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value.lower()):
        raise ValueError("缺有效的 SHA-256 指纹")
    return value.lower()


def check_registered_test(db, spec, view, split):
    """一个已获准的候选必须可追溯至同一数据版本、切分、公式和精验规则。"""
    seen = []
    batch = spec["batch_id"]
    completed = {(r["fold"], r["plan_sha256"], r["factor_id"], r["family"], r["formula_sha256"])
                 for r in _events(db, batch, "screen_complete")
                 if r["horizon"] == spec["primary_horizon"] and r["factor_category"] == spec["factor_category"]}
    for request in _events(db, batch, "rolling_test"):
        plan = request["split_plan"]
        if plan["view_sha256"] != view["sha256"] or plan["view_version"] != view["version"]:
            continue
        fold = at_fold(plan, view["dates"], request["fold"])
        if spec.get("fold", request["fold"]) != request["fold"]:
            continue
        if any(fold[name] != split[name] for name in ("Train", "Dev", "Test")):
            continue
        for candidate in request["candidates"]:
            if candidate["factor_id"] == spec["factor_id"]:
                family = candidate["family"]
                code = _sha(candidate["formula_sha256"])
                if ((request["fold"], digest(plan), spec["factor_id"], family, code) in completed
                        and spec.get("family_id", spec.get("family", family)) == family):
                    seen.append((code, _sha(candidate["plan_sha256"])))
    expected = (formula_token(spec), spec["admission_result"]["plan_sha256"])
    if set(seen) != {expected}:
        raise ValueError("本折未登记获准精验，或公式、切分、主期限及判据与揭晓前清单不符")


def _view_key(view):
    dates = view["dates"]
    if not dates or sorted(set(dates)) != dates or dates[-1] != view["end"] or dates[0] != view["start"]:
        raise ValueError("新旧交易日轴无法对齐")
    return {"version": view["version"], "sha256": _sha(view["sha256"]), "through": _day(dates[-1]),
            "dates_sha256": digest(dates)}


def freeze(db, plan, view):
    """先冻结全部比较臂、期限和揭晓点。相同市场日期只分配给一组联合试验。"""
    _authority(plan)
    _require(plan, ("start", "end", "arms", "baseline", "baseline_members", "cost_rule", "trade_rule",
                    "metric", "criterion", "multiplicity", "minimum_signals", "horizon", "trial_count"))
    today, key = _today(), _view_key(view)
    a, b, batch = _day(plan["start"]), _day(plan["end"]), plan["batch_id"]
    if a <= max(today, key["through"]) or a > b:
        raise ValueError("最终验证必须位于书面冻结与已知数据之后")
    h = _positive(plan["horizon"])
    minimum = _positive(plan["minimum_signals"])
    if h not in HORIZONS or (date.fromisoformat(b) - date.fromisoformat(a)).days < h + minimum:
        raise ValueError("期限错误或区间容不下最少观察数")
    arms = plan["arms"]
    if not isinstance(arms, list) or len(arms) < 2 or _positive(plan["trial_count"]) < len(arms) - 1:
        raise ValueError("基线、试验臂或历史试验次数缺失")
    ids = set()
    for arm in arms:
        _require(arm, ("id", "family", "plan_sha256", "formula_sha256"))
        _sha(arm["plan_sha256"])
        _sha(arm["formula_sha256"])
        ids.add(arm["id"])
    if (len(ids) != len(arms) or plan["baseline"] not in ids or
            not isinstance(plan["baseline_members"], list) or not all(
                isinstance(s, str) and s.strip() for s in plan["baseline_members"])
            or len(set(plan["baseline_members"])) != len(plan["baseline_members"])):
        raise ValueError("候选重复、基线或其成员清单无效")
    config = {"plan": plan, "view": key, "locked": today}
    with _write(db):
        if _overlap(db, a, b) or db.execute("SELECT 1 FROM exposure WHERE start<=? AND end>=?", (b, a)).fetchone():
            raise ValueError("窗口已接触或已锁给其他试验组，换名或换视图不能重置")
        db.execute("INSERT INTO frozen VALUES (?,?,?,?,?,?,?)",
                   (batch, a, b, "locked", today, stable_json(config), digest(config)))
        _event(db, batch, "locked", config)
    return {"batch": batch, "freeze_sha256": digest(config), "status": "待新增未见样本"}


def _frozen(db, batch, state="locked"):
    r = db.execute("SELECT * FROM frozen WHERE batch=?", (batch,)).fetchone()
    if not r or r["state"] != state:
        raise ValueError("没有对应的可用冻结记录，或窗口已经消费")
    conf = json.loads(r["config"])
    if r["hash"] != digest(conf):
        raise ValueError("冻结记录被改写")
    return r, conf


def commit_signals(db, batch, payload):
    """每日只登记全臂预测文件指纹，不接收收益。原件由信号生产方保存。"""
    day = _today()
    with _write(db):
        row, conf = _frozen(db, batch)
        if not row["start"] <= day <= row["end"] or payload.get("day") != day:
            raise ValueError("只能当天登记观察窗口内信号，不能补录")
        arms = {arm["id"] for arm in conf["plan"]["arms"]}
        if (payload.get("freeze_sha256") != row["hash"] or not isinstance(payload.get("signals"), dict)
                or set(payload["signals"]) != arms):
            raise ValueError("信号与冻结清单不一致")
        for h in payload["signals"].values():
            _sha(h)
        previous = db.execute("SELECT hash FROM signals WHERE batch=? AND day=?", (batch, day)).fetchone()
        if previous:
            if previous[0] != digest(payload):
                raise ValueError("同日信号已锁定，不能替换")
            return previous[0]
        db.execute("INSERT INTO signals VALUES (?,?,?)", (batch, day, digest(payload)))
        _event(db, batch, "signals", payload)
    return digest(payload)


def _mature_days(db, batch, conf, view):
    plan, old = conf["plan"], conf["view"]
    if _today() < plan["end"] or _view_key(view)["through"] < plan["end"]:
        return []
    dates = view["dates"]
    if digest([d for d in dates if d <= old["through"]]) != old["dates_sha256"]:
        raise ValueError("新视图更改了冻结时的交易日轴")
    # 更新视图须由视图生产方给出原始数据前缀核验回执，不以日期相同代替数值一致。
    if view.get("verified_prefix_sha256") != old["sha256"]:
        raise ValueError("缺已核验的历史前缀指纹")
    days = [d for d in dates if plan["start"] <= d <= plan["end"]]
    if not days or days[0] != plan["start"] or days[-1] != plan["end"]:
        raise ValueError("预登记起止非交易日，不能事后改窗")
    mature = days[:-(plan["horizon"] + 1)]
    if len(mature) < plan["minimum_signals"]:
        raise ValueError("窗口已到期，实际成熟信号日少于冻结下限，不能延长或改窗")
    saved = {r[0] for r in db.execute("SELECT day FROM signals WHERE batch=?", (batch,))}
    if not saved.issuperset(mature):
        raise ValueError("冻结后逐日预测凭证不完整，不得用事后信号代替")
    return mature


def _verify_prefix(old, source, current):
    """公开版不访问行情。提供方须先核对原始数值前缀并保留凭证。"""
    raise ValueError("公开版不自动读取旧视图；请由数据提供方核验前缀后提供 verified_prefix_sha256")


def open_final(db, batch, view, *, previous_view=None):
    """先原子占用，再交给授权检验方。任何一臂出错也不会自动退回到未见。"""
    if previous_view is not None:
        _, frozen = _frozen(db, batch)
        if _today() >= frozen["plan"]["end"] and view["end"] >= frozen["plan"]["end"]:
            view = _verify_prefix(frozen["view"], previous_view, view)
    with _write(db):
        row, conf = _frozen(db, batch)
        days = _mature_days(db, batch, conf, view)
        if not days:
            return {"batch": batch, "status": "待新增未见样本"}
        db.execute("UPDATE frozen SET state='opened' WHERE batch=?", (batch,))
        _event(db, batch, "opened", {"view": _view_key(view), "mature_days": days})
    return {"batch": batch, "status": "opened", "freeze_sha256": row["hash"], "mature_days": days}


def close_final(db, batch, evidence):
    """结果仅登记整批证据指纹。失败记为已使用，禁止挑选部分成功臂。"""
    with _write(db):
        failure = evidence.get("error")
        if "error" in evidence and (not isinstance(failure, str) or not failure.strip() or "results" in evidence):
            raise ValueError("失败回执只填明确原因，不得同时报成功结果")
        # 已到期但缺交易日或信号的窗口允许明确报失败。不能提前解除封存。
        status = db.execute("SELECT state FROM frozen WHERE batch=?", (batch,)).fetchone()
        unopened = failure and status and status[0] == "locked"
        row, conf = _frozen(db, batch, "locked" if unopened else "opened")
        if unopened and _today() < row["end"]:
            raise ValueError("冻结窗口尚未到期，不可提前结案")
        if evidence.get("freeze_sha256") != row["hash"]:
            raise ValueError("结果未绑定原冻结批次")
        state = "failed" if evidence.get("error") else "revealed"
        plan = conf["plan"]
        if state == "revealed":
            if (not isinstance(evidence.get("results"), dict)
                    or set(evidence["results"]) != {x["id"] for x in plan["arms"]}):
                raise ValueError("须一次性登记全臂结果")
            for token in evidence["results"].values():
                _sha(token)
        db.execute("UPDATE frozen SET state=? WHERE batch=?", (state, batch))
        _event(db, batch, state, evidence)
        members = [(r["id"], r["family"], r["formula_sha256"], "final_arm") for r in plan["arms"]]
        members += [(name, "", "", "final_baseline") for name in plan["baseline_members"]]
        db.executemany("INSERT OR IGNORE INTO exposure VALUES (?,?,?,?,?,?,?,?,?)", [
            (batch, role, row["start"], row["end"], fid, family, formula, "forward", row["hash"])
            for fid, family, formula, role in members])
    return state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("folds", "freeze", "record", "screen-complete", "register-test", "signals", "open", "close", "status"):
        sub = commands.add_parser(name)
        sub.add_argument("--registry", type=Path, required=name != "folds", help="本人跨批次登记 SQLite 路径")
        sub.add_argument("--view", type=Path, required=name in ("folds", "freeze", "register-test", "open"), help="本人交易日历与输入版本 JSON")
        sub.add_argument("--out", type=Path, help="新建回执文件；省略时输出 JSON")
        if name not in ("open", "status"):
            sub.add_argument("--input", required=True, type=Path)
        if name in ("signals", "open", "close"):
            sub.add_argument("--batch", required=True)
    args = parser.parse_args(argv)
    if args.out and args.out.exists():
        parser.error("回执文件已存在，请使用新路径")
    data = json.loads(args.input.read_text(encoding="utf-8-sig")) if hasattr(args, "input") else None
    view = json.loads(args.view.read_text(encoding="utf-8-sig")) if args.view else None
    if args.command == "folds":
        result = expand_folds(data, view["dates"])
    else:
        with closing(connect_registry(args.registry)) as db:
            if args.command == "record":
                record_uses(db, data)
                result = {"reported": len(data)}
            elif args.command == "screen-complete":
                record_screen_completed(db, data)
                result = {"result_sha256": digest(data), "completed": True, "approval": False}
            elif args.command == "register-test":
                result = register_rolling_test(db, data, view)
            elif args.command == "freeze":
                result = freeze(db, data, view)
            elif args.command == "signals":
                result = commit_signals(db, args.batch, data)
            elif args.command == "open":
                result = open_final(db, args.batch, view)
            elif args.command == "close":
                result = close_final(db, args.batch, data)
            else:
                result = {"today": _today(),
                          "pending_windows": db.execute("SELECT COUNT(*) FROM frozen WHERE state='locked'").fetchone()[0],
                          "uses": db.execute("SELECT COUNT(*) FROM exposure").fetchone()[0],
                          "batches": [dict(r) for r in db.execute(
                              "SELECT batch,start,end,state,locked,hash FROM frozen ORDER BY locked")]}
    content = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content + "\n")
    else:
        print(content)
    return 0


if __name__ == "__main__":
    main()
