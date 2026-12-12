"""用户个人库。只登记定义及可选证据快照，不调用生产登记器，也不执行导入的公式。"""
from __future__ import annotations

import argparse
import csv
from contextlib import closing
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 键 {key}")
        result[key] = value
    return result


def _load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)


def _date(value):
    if type(value) is not str or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期应为 YYYY-MM-DD")
    return value


def _columns(reader):
    keys = reader.fieldnames
    if not keys or len(set(keys)) != len(keys) or any(not key.strip() for key in keys):
        raise ValueError("CSV 表头为空或重复")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"第 {reader.line_num} 行与表头列数不符")
        yield {key: s.strip() for key, s in row.items()}


def _csv_records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in _columns(csv.DictReader(stream)):
            item = {key: s for key, s in row.items() if s}
            for key in ("direction", "horizon"):
                if key in item:
                    item[key] = int(item[key])
            if "synthetic" in item:
                if item["synthetic"].lower() not in ("true", "false"):
                    raise ValueError("synthetic 仅填 true 或 false")
                item["synthetic"] = item["synthetic"].lower() == "true"
            if "tags" in item:
                item["tags"] = [s.strip() for s in item["tags"].split("|")]
            if "roles" in item:
                item["roles"] = json.loads(item["roles"], object_pairs_hook=_unique)
            yield item


def _nav(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if set(rows.fieldnames or []) != {"date", "nav"}:
            raise ValueError("净值 CSV 表头应为 date,nav")
        return [{"date": r["date"], "nav": float(r["nav"])} for r in _columns(rows)]


def _roles(roles, selected):
    if not isinstance(roles, dict) or not roles or any(
        not name.strip() or role not in ("candidate", "baseline", "diagnostic")
        for name, role in roles.items()
    ):
        raise ValueError("roles 应完整列出试验名和角色")
    if not isinstance(selected, str) or roles.get(selected) != "candidate":
        raise ValueError("selected 须对应 roles 中的候选")


def _bind(row, key, expected):
    if key in row and row[key] != expected:
        raise ValueError(f"{key} 与证据不一致")
    row[key] = expected


def _verify_evidence(row):
    # 入库可以只有定义。提交结果时，核对其定义、窗口和能直接检查的统计口径。
    if "summary" in row:
        summary = row["summary"]
        if (not isinstance(summary, dict) or summary.get("kind") != "factor_diagnostics"
                or type(summary.get("schema_version")) is not int or summary["schema_version"] != 1
                or type(summary.get("direction")) is not int or type(summary.get("horizon")) is not int
                or not isinstance(summary.get("input"), dict)
                or not isinstance(summary.get("ic"), dict) or not isinstance(summary.get("coverage"), dict)
                or not isinstance(summary.get("group_returns"), dict)):
            raise ValueError("需要 factor_eval 生成的 summary.json")
        for key in ("direction", "horizon"):
            _bind(row, key, summary[key])
        for key in ("start", "end"):
            _bind(row, key, summary["input"][key])
        if summary.get("data_origin") in ("synthetic_demo", "synthetic_replay"):
            _bind(row, "synthetic", True)
        coverage = summary["coverage"]
        counts = [coverage[k] for k in ("common_rows", "scored_eligible_rows", "eligible_rows")]
        counts.append(summary["input"]["rows"])
        days, used = summary["input"]["dates"], coverage["dates_with_ic"]
        if (any(type(n) is not int for n in [*counts, days, used])
                or not 0 < counts[0] <= counts[1] <= counts[2] <= counts[3]
                or not 0 <= used <= days <= counts[3] or summary["ic"]["n_obs"] != used
                or counts[1] - counts[0] != coverage["missing_labels_on_scored_eligible"]):
            raise ValueError("因子覆盖率或有效日数与摘要不一致")
        groups = summary["group_returns"]
        # high_minus_low 是两端收益差，另列在同一摘要内，不计作一个分组。
        group_count = summary["groups"]
        if (type(group_count) is not int or group_count < 2 or len(groups) != group_count + 1
                or set(groups) != {"high_minus_low", *(f"group_{i}" for i in range(1, group_count + 1))}
                or any(not isinstance(item, dict) or "mean" not in item for item in groups.values())):
            raise ValueError("因子分组数量或摘要不完整")
        ic = summary["ic"]["mean"]
        if ic is not None and (type(ic) not in (int, float) or abs(ic) > 1.0000001):
            raise ValueError("IC 超出取值范围")

    if "report" in row:
        report = row["report"]
        if (not isinstance(report, dict) or report.get("research_authorization") is not False
                or report.get("status") not in ("diagnostics_only", "blocked", "closed", "watch", "eligible_for_review")
                or not isinstance(report.get("dev_range"), list) or len(report["dev_range"]) != 2
                or not isinstance(report.get("pbo_cscv"), dict) or not isinstance(report.get("dsr"), dict)):
            raise ValueError("需要 strategy_eval 生成的 report.json，不能将诊断当作研究授权")
        _bind(row, "roles", report["roles"])
        _bind(row, "selected", report["selected_trial"])
        _roles(row["roles"], row["selected"])
        for key, day in zip(("start", "end"), report["dev_range"]):
            _bind(row, key, day)
        count = list(row["roles"].values()).count("candidate")
        if count < 2 or type(report["n_candidates"]) is not int or report["n_candidates"] != count:
            raise ValueError("报告的候选数与角色清单不一致")
        if report.get("synthetic_only") is True:
            _bind(row, "synthetic", True)
        pbo, dsr = report["pbo_cscv"], report["dsr"]
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (pbo["pbo"], dsr["dsr"])):
            raise ValueError("PBO 或 DSR 超出取值范围")
        if (type(pbo["used_days"]) is not int or pbo["used_days"] <= 0
                or type(dsr["n_obs"]) is not int or dsr["n_obs"] != pbo["used_days"]):
            raise ValueError("两个统计量的观测数不同")
        bounds = dsr["date_range"]
        if (not isinstance(bounds, list) or len(bounds) != 2 or bounds != pbo["date_range"]
                or not row["start"] <= _date(bounds[0]) <= _date(bounds[1]) <= row["end"]):
            raise ValueError("两个统计量的样本窗口不同或超出开发期")

    if "nav" in row:
        if not isinstance(row["nav"], list) or not row["nav"]:
            raise ValueError("净值表不能为空")
        last = ""
        for point in row["nav"]:
            if not isinstance(point, dict) or set(point) != {"date", "nav"}:
                raise ValueError("净值记录需要 date 和 nav")
            day, value = _date(point["date"]), point["nav"]
            if day <= last or type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError("净值应为正有限数，日期唯一并递增")
            last = day


def _normalize(kind, item, folder=None):
    if not isinstance(item, dict):
        raise ValueError("每条记录应是 JSON 对象")
    row = dict(item)
    common = {"id", "version", "name", "source", "notes", "tags", "start", "end", "synthetic"}
    factor = kind == "factor"
    fields = {"formula", "horizon", "direction"} if factor else {"rules", "cost", "benchmark", "roles", "selected"}
    attachments = ("summary",) if factor else ("report", "nav")
    # 外部记录只能引用明确指定的本地附件，快照还原只读取已嵌入的内容。
    allowed = {key + "_file" for key in attachments} if folder is not None else {*attachments, "hashes"}
    extra = row.keys() - common - fields - allowed
    if extra:
        raise ValueError(f"{kind} 记录不支持字段 {sorted(extra)}")
    required = {"id", "version", "name", "formula" if factor else "rules"}
    for key in sorted(required | (row.keys() & {"source", "notes", "cost", "benchmark"})):
        if not isinstance(row.get(key), str) or not row[key].strip() or row[key] != row[key].strip():
            raise ValueError(f"{key} 须为非空字符串且无首尾空白")
    if "synthetic" in row and type(row["synthetic"]) is not bool:
        raise ValueError("synthetic 须为布尔值")
    tags = row.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ValueError("tags 须为非空字符串组成的列表")
    if factor:
        if type(row.get("direction")) is not int or row["direction"] not in (-1, 1):
            raise ValueError("direction 须为整数 1 或 -1")
        if type(row.get("horizon")) is not int or row["horizon"] < 1:
            raise ValueError("horizon 须为正整数")
    elif "selected" in row or "roles" in row:
        _roles(row.get("roles"), row.get("selected"))

    if folder is not None:
        for key in attachments:
            ref = key + "_file"
            if ref not in row:
                continue
            name = row.pop(ref)
            if not isinstance(name, str) or not name.strip() or Path(name).is_absolute():
                raise ValueError(f"{ref} 应使用相对路径")
            path = (folder / name).resolve()
            if not path.is_relative_to(folder):
                raise ValueError(f"{ref} 超出输入文件所在目录")
            row[key] = _nav(path) if key == "nav" else _load(path)
    _verify_evidence(row)
    if "start" in row or "end" in row:
        if _date(row.get("start")) > _date(row.get("end")):
            raise ValueError("窗口起止倒置")
    hashes = {key: _digest(row[key]) for key in attachments if key in row}
    if folder is None and row.get("hashes") != hashes:
        raise ValueError("附件摘要不符")
    row["hashes"] = hashes
    return row


def _key(row):
    return row["id"], row["version"]


def _parse(kind, path):
    # 同一批次先完整解析，任意一条非法都不写库。
    path = Path(path).resolve()
    folder = path.parent
    if path.suffix.lower() == ".csv":
        raw = list(_csv_records(path))
    elif path.suffix.lower() == ".json":
        raw = _load(path)
        if isinstance(raw, dict) and "schema" in raw:
            if raw["schema"] != "personal-library-v1" or raw.get("kind") != kind:
                raise ValueError("快照类型或版本不匹配")
            if raw.get("sha256") != _digest({"kind": kind, "records": raw.get("records")}):
                raise ValueError("快照摘要不符")
            raw, folder = raw["records"], None
        elif isinstance(raw, dict):
            raw = [raw]
    else:
        raise ValueError("仅支持 JSON 或 CSV 记录")
    if not isinstance(raw, list) or (not raw and folder is not None):
        raise ValueError("请至少提供一条记录")
    rows = []
    for index, item in enumerate(raw, 1):
        try:
            rows.append(_normalize(kind, item, folder))
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise ValueError(f"第 {index} 条记录无效，{exc}") from exc
    return rows


def _open(kind, root, create=False):
    db = root / "personal.sqlite3"
    if create:
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise ValueError("初始化需要新目录或空目录，不能混用已有库")
        with db.open("xb"):
            pass
    if not db.is_file() or db.is_symlink():
        raise ValueError("未找到独立的 personal.sqlite3，请先在空目录 init")
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True)
    try:
        if create:
            with conn:
                conn.execute("CREATE TABLE library (schema TEXT NOT NULL, kind TEXT NOT NULL)")
                conn.execute("INSERT INTO library VALUES ('personal-library-v1', ?)", (kind,))
                conn.execute("CREATE TABLE entries (id TEXT, version TEXT, payload TEXT NOT NULL, "
                             "sha256 TEXT NOT NULL, PRIMARY KEY (id, version))")
        if conn.execute("SELECT schema,kind FROM library").fetchall() != [("personal-library-v1", kind)]:
            raise ValueError("库类型或版本不符，请分别指定因子库与策略库目录")
        return conn
    except Exception:
        conn.close()
        raise


def _read(conn, kind):
    records = []
    for ident, version, data, signature in conn.execute("SELECT * FROM entries ORDER BY id, version"):
        row = _normalize(kind, json.loads(data, object_pairs_hook=_unique))
        if _key(row) != (ident, version) or _digest(row) != signature:
            raise ValueError(f"请核对记录及其指纹 {ident} / {version}")
        records.append(row)
    return records


def _add(conn, kind, rows):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        seen = {_key(row): _digest(row) for row in _read(conn, kind)}
        added = 0
        for item in rows:
            key = _key(item)
            signature = _digest(item)
            if key in seen:
                if signature != seen[key]:
                    raise ValueError(f"{key[0]} / {key[1]} 已登记不同内容，请给修订记录新版本")
                continue
            conn.execute("INSERT INTO entries VALUES (?,?,?,?)", (*key, _json(item), signature))
            seen[key] = signature
            added += 1
    return added


def _dashboard(kind, rows):
    template = Path(__file__).with_name("personal_dashboard.html").read_text(encoding="utf-8")
    bank = Path(__file__).parent / "report" / f"{kind}_dashboard.html"
    # 共享两套原看板的组件样式。个人记录没有完整的聚类和准入数据，单独填充简版字段。
    _, start, body = bank.read_text(encoding="utf-8").partition("<style>")
    css, end, _ = body.partition("</style>")
    if not start or not end or not css.strip() or template.count("__BANK_CSS__") != 1:
        raise ValueError("缺少原看板样式或个人视图插槽")
    template = template.replace("__BANK_CSS__", css)
    marker = "__LIBRARY_DATA__"
    if template.count(marker) != 1:
        raise ValueError("看板模板缺少唯一数据位置")
    payload = _json({"kind": kind, "records": rows})
    # 包括用户输入的公式在内，文本只能作为数据进入 HTML。
    payload = payload.replace("<", r"\u003c").replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")
    return ("<!-- personal-library-v1 " + kind + " -->\n" + template.replace(marker, payload)).encode("utf-8")


def _refresh(conn, kind, root):
    # 登记已提交。再次获取写锁后读取最新版本，避免并发导出较早快照。
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = _read(conn, kind)
        content = _dashboard(kind, rows)
        target = root / "dashboard.html"
        if target.is_symlink():
            raise ValueError("拒绝写入看板符号链接")
        if target.exists():
            with target.open("rb") as stream:
                if stream.readline(100) != content.splitlines(keepends=True)[0]:
                    raise ValueError("dashboard.html 不是本库生成的文件，请先保留原件")
        draft = root / (".dashboard-" + uuid4().hex + ".tmp")
        with draft.open("xb") as stream:
            stream.write(content)
        os.replace(draft, target)
        return len(rows)


def _run(kind, args):
    root = args.library
    cmd = args.command
    items = _parse(kind, args.input) if cmd == "add" else []
    state = {"kind": kind, "library": str(root), "research_authorization": False}
    with closing(_open(kind, root, cmd == "init")) as conn:
        if cmd == "add":
            added = _add(conn, kind, items)
            state.update(added=added, unchanged=len(items) - added)
        if cmd in ("init", "add", "export-dashboard"):
            try:
                state["count"] = _refresh(conn, kind, root)
            except (OSError, ValueError, sqlite3.Error) as exc:
                state.update(status="dashboard_failed", committed=cmd in ("init", "add"),
                             error=str(exc), recovery="保留库文件，排除错误后运行 export-dashboard")
                return state
            state["dashboard"] = str(root / "dashboard.html")
        else:
            records = _read(conn, kind)
            state["count"] = len(records)
            if cmd == "list":
                state["records"] = [{k: v for k, v in r.items() if k not in ("summary", "report", "nav")}
                                    for r in records]
            elif cmd == "show":
                match = [r for r in records if _key(r) == (args.id, args.version)]
                if not match:
                    raise ValueError("没有该标识和版本的记录")
                state["record"] = match[0]
            elif cmd == "validate":
                path = root / "dashboard.html"
                if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise ValueError("数据库结构检查失败")
                if not path.is_file() or path.is_symlink() or path.read_bytes() != _dashboard(kind, records):
                    raise ValueError("结构化记录校验通过，看板缺失或过期。请运行 export-dashboard")
                state["dashboard_current"] = True
            elif cmd == "export":
                if args.output.suffix.lower() != ".json":
                    raise ValueError("快照输出文件须为 .json")
                package = {"kind": kind, "records": records}
                package.update(schema="personal-library-v1", sha256=_digest(package))
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("x", encoding="utf-8", newline="\n") as out:
                    out.write(_json(package) + "\n")
                state["snapshot"] = str(args.output)
                state["sha256"] = package["sha256"]
    return {**state, "status": "ok"}


def main(kind, argv=None):
    label = {"factor": "因子", "strategy": "策略"}[kind]
    cli = argparse.ArgumentParser(description=f"个人{label}库。离线登记和查阅，不晋升正式研究资产。")
    tasks = cli.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("init", "初始化空目录和离线看板"), ("add", "批量登记或从 JSON 快照恢复"),
        ("list", "列出记录索引"), ("show", "按标识和版本查看完整记录"),
        ("validate", "校验结构化记录及看板一致性"), ("export", "导出可迁移 JSON 快照"),
        ("export-dashboard", "从库重新生成离线 HTML"),
    ):
        cmd = tasks.add_parser(name, help=help_text)
        cmd.add_argument("--library", type=Path, required=True, help="此个人库专用目录")
        if name == "add":
            cmd.add_argument("--input", type=Path, required=True, help="JSON 单条、数组、快照或 CSV 表")
        if name == "show":
            cmd.add_argument("--id", required=True)
            cmd.add_argument("--version", required=True)
        if name == "export":
            cmd.add_argument("--output", type=Path, required=True, help="尚不存在的 .json 文件")
    args = cli.parse_args(argv)
    try:
        result = _run(kind, args)
        print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 0 if result["status"] == "ok" else 3
    except (OSError, ValueError, TypeError, KeyError, OverflowError, csv.Error, sqlite3.Error) as exc:
        print(f"{kind}_library: {exc}", file=sys.stderr)
        return 2
