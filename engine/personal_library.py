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
        statistics_version = report.get("statistics_version", "v9.2")
        if statistics_version not in ("v9.2", "v9.3"):
            raise ValueError("报告统计版本仅支持 v9.2 或 v9.3")
        if "statistics_version" in row and row["statistics_version"] != statistics_version:
            raise ValueError("记录的 statistics_version 与报告不一致")
        # 旧快照不补写版本键，保持其原内容与指纹；展示层单独标明旧口径。
        for key, day in zip(("start", "end"), report["dev_range"]):
            _bind(row, key, day)
        count = list(row["roles"].values()).count("candidate")
        if count < (1 if statistics_version == "v9.3" else 2) or type(report["n_candidates"]) is not int or report["n_candidates"] != count:
            raise ValueError("报告的候选数与角色清单不一致")
        if report.get("synthetic_only") is True:
            _bind(row, "synthetic", True)
        pbo, dsr = report["pbo_cscv"], report["dsr"]
        probabilities = [dsr["dsr"]]
        if statistics_version == "v9.3":
            benchmark = report.get("benchmark")
            if not isinstance(benchmark, str) or not benchmark.strip():
                raise ValueError("v9.3 报告需要明确基准")
            _bind(row, "benchmark", benchmark)
            mapping = report.get("path_map")
            candidates = {name for name, role in row["roles"].items() if role == "candidate"}
            if (not isinstance(mapping, dict) or set(mapping) != candidates
                    or any(not isinstance(name, str) or name not in candidates for name in mapping.values())
                    or any(mapping[name] != name for name in mapping.values())):
                raise ValueError("v9.3 候选路径映射与角色清单不一致")
            unique = len(set(mapping.values()))
            effective = report.get("N_eff")
            if (type(pbo.get("n_trials")) is not int or pbo["n_trials"] != unique
                    or type(effective) not in (int, float) or not math.isfinite(effective)
                    or not 1 <= effective <= unique + 1e-10 or dsr.get("n_trials") != effective):
                raise ValueError("去重路径数或有效试验数不一致")
            if unique == 1:
                if pbo.get("pbo") is not None or pbo.get("pbo_unavailable_reason") != "single_unique_path":
                    raise ValueError("单一路径的排名 PBO 必须为空并注明原因")
            else:
                probabilities.append(pbo["pbo"])
                if pbo.get("pbo_unavailable_reason") is not None:
                    raise ValueError("多路径 PBO 不应标记为单一路径缺项")
            probabilities.extend([pbo.get("prob_oos_loss"), pbo.get("prob_absolute_loss")])
            splits, relative, absolute = (pbo.get(key) for key in ("n_splits", "n_oos_loss", "n_absolute_loss"))
            if (any(type(value) is not int for value in (splits, relative, absolute)) or splits <= 0
                    or not 0 <= relative <= splits or not 0 <= absolute <= splits):
                raise ValueError("留出检查次数无效")
            if (type(report.get("F2")) is not bool or report["F2"] != (10 * relative >= 3 * splits)
                    or not math.isclose(pbo["prob_oos_loss"], relative / splits, abs_tol=1e-6)
                    or not math.isclose(pbo["prob_absolute_loss"], absolute / splits, abs_tol=1e-6)):
                raise ValueError("F2 或留出概率与相对/绝对计数不一致")
        else:
            probabilities.append(pbo["pbo"])
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in probabilities):
            raise ValueError("PBO 或 DSR 超出取值范围")
        if (type(pbo["used_days"]) is not int or pbo["used_days"] <= 0
                or type(dsr["n_obs"]) is not int or dsr["n_obs"] != pbo["used_days"]):
            raise ValueError("两个统计量的观测数不同")
        bounds = dsr["date_range"]
        if (not isinstance(bounds, list) or len(bounds) != 2 or bounds != pbo["date_range"]
                or not row["start"] <= _date(bounds[0]) <= _date(bounds[1]) <= row["end"]):
            raise ValueError("两个统计量的样本窗口不同或超出开发期")
        if statistics_version == "v9.3" and (bounds != report["dev_range"] or pbo["used_days"] != report.get("input_days")):
            raise ValueError("v9.3 必须保留完整开发期日历")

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
    fields = {"formula", "horizon", "direction"} if factor else {"rules", "cost", "benchmark", "roles", "selected", "statistics_version"}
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
    if "statistics_version" in row and row["statistics_version"] not in ("v9.2", "v9.3"):
        raise ValueError("statistics_version 仅支持 v9.2 或 v9.3")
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


def _report(kind):
    if kind == "factor":
        from .report import factor_report
        return factor_report
    from .report import strategy_report
    return strategy_report


def _version(version):
    if not isinstance(version, str) or not version or version.strip() != version:
        raise ValueError("全库报表须有非空字符串 version")
    return version


def _parse(kind, path):
    # 一次提交可以是单条、批量记录、原版结果清单或可迁移快照。
    path = Path(path).resolve()
    if path.is_dir():
        path = path / "report.json"
        if path.is_symlink():
            raise ValueError("结果目录入口不能是符号链接")
    folder = path.parent
    sources = []
    if path.suffix.lower() == ".csv":
        raw = list(_csv_records(path))
    elif path.suffix.lower() == ".json":
        raw = _load(path)
        if isinstance(raw, dict) and raw.get("schema") == f"{kind}-report-v1":
            version = _version(raw.get("version"))
            source = _report(kind).load_source(folder, raw)
            # 固定成与备份恢复相同的可移植数据。之后的重建不依赖原路径。
            source = json.loads(_json(source))
            sources.append({"version": version, "data": source})
            raw, folder = [], None
        elif isinstance(raw, dict) and "schema" in raw:
            if raw["schema"] not in ("personal-library-v1", "personal-library-v2") or raw.get("kind") != kind:
                raise ValueError("快照类型或版本不匹配")
            body = {"kind": kind, "records": raw["records"]}
            if raw["schema"] == "personal-library-v2":
                sources = raw["sources"]
                if not isinstance(sources, list) or not sources:
                    raise ValueError("快照的全库版本为空")
                body["sources"] = sources
            if raw.get("sha256") != _digest(body):
                raise ValueError("快照摘要不符")
            raw, folder = raw["records"], None
        elif isinstance(raw, dict):
            raw = [raw]
    else:
        raise ValueError("仅支持 JSON、CSV 或含 report.json 的结果目录")
    if not isinstance(raw, list) or (not raw and folder is not None):
        raise ValueError("请至少提供一条记录")
    rows = []
    for index, item in enumerate(raw, 1):
        try:
            rows.append(_normalize(kind, item, folder))
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise ValueError(f"第 {index} 条记录无效，{exc}") from exc
    for snapshot in sources:
        if not isinstance(snapshot, dict) or set(snapshot) != {"version", "data"}:
            raise ValueError("全库版本结构有误")
        _version(snapshot["version"])
        source = snapshot["data"]
        if (not isinstance(source, dict) or source.get("schema") != f"{kind}-report-v1"
                or source.get("version") != snapshot["version"]):
            raise ValueError("全库结果类型或版本与清单不一致")
        # 验证转换只依赖已保存的字段，避免入库后丢失本机路径导致无法重建。
        _report(kind).render([], source)
    return rows, sources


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


def _sources(conn):
    # v5 目录没有版本表。只读操作不改旧库，首次导入全库结果时再加表。
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reports'").fetchone():
        return []
    versions = []
    for version, payload, signature in conn.execute("SELECT version,payload,sha256 FROM reports ORDER BY seq"):
        item = {"version": _version(version), "data": json.loads(payload, object_pairs_hook=_unique)}
        if _digest(item) != signature:
            raise ValueError(f"请核对全库版本及其指纹 {version}")
        versions.append(item)
    return versions


def _add(conn, kind, rows, sources):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        seen = {_key(row): _digest(row) for row in _read(conn, kind)}
        previous = _sources(conn)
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

        # 一份矩阵、聚类及其成员只在同一全库版本内有效。重新提交旧版本不改变当前版本。
        if sources:
            conn.execute("CREATE TABLE IF NOT EXISTS reports (seq INTEGER PRIMARY KEY, version TEXT UNIQUE, "
                         "payload TEXT NOT NULL, sha256 TEXT NOT NULL)")
        existing = {s["version"]: _digest(s) for s in previous}
        for item in sources:
            version, signature = item["version"], _digest(item)
            if version in existing:
                if existing[version] != signature:
                    raise ValueError(f"全库版本 {version} 已有不同内容，请更新 version")
                continue
            conn.execute("INSERT INTO reports(version,payload,sha256) VALUES (?,?,?)",
                         (version, _json(item["data"]), signature))
            existing[version] = signature
            added += 1
        if seen:
            for item in previous + sources:
                if any((key, item["version"]) in seen for key in _report(kind).members(item["data"])):
                    raise ValueError("单独登记的标识及版本与全库成员重复，请核对来源或更换版本")
    return added


_FILES = {
    "factor": ("因子总表_v9.xlsx", "dashboard.html"),
    "strategy": ("策略库汇总总表.csv", "策略库汇总总表.md", "dashboard.html"),
}


def _dashboard(kind, rows, source):
    # 公开入口、个人登记和无需建库的直接导出只调用原版模板和表格逻辑。
    payload = _report(kind).render(rows, source)
    html = f"<!-- personal-library-v1 {kind} -->\n" + payload[0]
    if kind == "factor":
        from .report.factor_excel import workbook_bytes
        tables = [workbook_bytes(payload[1])]
    else:
        tables = [payload[1], payload[2]]
    return dict(zip(_FILES[kind], [*tables, html.encode("utf-8")], strict=True))


def _describe(kind, rows, sources, state):
    source = sources[-1]["data"] if sources else None
    members = _report(kind).members(source) if source is not None else {}
    state["count"] = len(rows) + len(members)
    if sources:
        state["report_versions"] = [item["version"] for item in sources]
        state["current_version"] = sources[-1]["version"]
        state["current_members"] = len(members)
    return source, members


def _publish(root, outputs, state, conn=None):
    # 文件写入标记存在库内，防止覆盖同名的手工报表。旧 HTML 只认原生成器的标识行。
    written = {}
    if conn is not None:
        conn.execute("CREATE TABLE IF NOT EXISTS rendered (name TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
        written = dict(conn.execute("SELECT name,sha256 FROM rendered"))
    state["outputs"] = {}
    state.setdefault("pending", list(outputs))
    for name, data in outputs.items():
        target = root / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"目标不是普通文件 {name}")
        if target.exists():
            old = target.read_bytes()
            if name in written:
                owned = hashlib.sha256(old).hexdigest() == written[name]
            else:
                owned = (name == "dashboard.html" and conn is not None
                         and old.startswith(data.partition(b"\n")[0] + b"\n"))
            if not owned:
                raise ValueError(f"{name} 为其他文件或已手动修改，请先移至其他位置")
    for name, data in outputs.items():
        target = root / name
        signature = hashlib.sha256(data).hexdigest()
        if written.get(name) != signature or not target.exists():
            draft = root / (".dashboard-" + uuid4().hex + ".tmp")
            with draft.open("xb") as stream:
                stream.write(data)
            os.replace(draft, target)
            if conn is not None:
                conn.execute("INSERT OR REPLACE INTO rendered VALUES (?,?)", (name, signature))
        state["outputs"][name] = str(target)
        state["pending"].remove(name)
    state["dashboard"] = str(root / "dashboard.html")


def _refresh(conn, kind, root, state):
    # 已提交登记。再次取写锁，防止并发导出过期版本。单个文件受阻时，保留前面已成功写出的文件指纹。
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        rows, sources = _read(conn, kind), _sources(conn)
        source, _ = _describe(kind, rows, sources, state)
        outputs = _dashboard(kind, rows, source)
        try:
            _publish(root, outputs, state, conn)
        except (OSError, ValueError) as exc:
            state["error"] = str(exc)


def _snapshot(kind, records, sources, path, state):
    if path.suffix.lower() != ".json":
        raise ValueError("快照输出文件须为 .json")
    package = {"kind": kind, "records": records}
    if sources:
        package["sources"] = sources
    package.update(schema="personal-library-v2" if sources else "personal-library-v1", sha256=_digest(package))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(_json(package) + "\n")
    state.update(snapshot=str(path), sha256=package["sha256"])


def _run(kind, args):
    cmd = args.command
    state = {"kind": kind, "research_authorization": False, "status": "ok"}
    if cmd == "demo-source":
        args.out.mkdir(parents=True, exist_ok=False)
        _report(kind).demo_source(args.out)
        state["manifest"] = str(args.out / "report.json")
        return state
    if cmd in ("add", "render"):
        items, incoming = _parse(kind, args.input)
    if cmd == "render":
        if args.version:
            incoming = [s for s in incoming if s["version"] == args.version]
            if not incoming:
                raise ValueError("未找到所选全库版本")
        source, _ = _describe(kind, items, incoming, state)
        outputs = _dashboard(kind, items, source)
        args.out.mkdir(parents=True, exist_ok=False)
        _publish(args.out, outputs, state)
        return state

    root = args.library
    state["library"] = str(root)
    with closing(_open(kind, root, cmd == "init")) as conn:
        if cmd == "add":
            added = _add(conn, kind, items, incoming)
            state.update(added=added, unchanged=len(items) + len(incoming) - added)
        if cmd in ("init", "add", "export-dashboard"):
            state["pending"] = list(_FILES[kind])
            try:
                _refresh(conn, kind, root, state)
            except (OSError, ValueError, sqlite3.Error, ImportError, KeyError, TypeError, IndexError, OverflowError) as exc:
                state["error"] = str(exc)
            if "error" in state:
                state.update(status="dashboard_failed", committed=cmd in ("init", "add"),
                             recovery="保留库文件，核对未刷新的报表，排除错误后运行 export-dashboard")
            return state

        conn.execute("BEGIN")
        records, sources = _read(conn, kind), _sources(conn)
        source, members = _describe(kind, records, sources, state)
        if cmd == "list":
            state["records"] = [{k: v for k, v in r.items() if k not in ("summary", "report", "nav")}
                                for r in records]
            for ident, row in members.items():
                state["records"].append({"id": ident, "version": state["current_version"],
                                         "name": row.get("cn_name") or row.get("name") or ident,
                                         "source": "report.json"})
        elif cmd == "show":
            for row in records:
                if _key(row) == (args.id, args.version):
                    state["record"] = row
                    return state
            for saved in sources:
                if saved["version"] == args.version:
                    row = _report(kind).members(saved["data"]).get(args.id)
                    if row is not None:
                        state.update(record=row, report_version=args.version)
                        return state
            raise ValueError("没有该标识和版本的记录")
        elif cmd == "validate":
            if conn.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("数据库结构检查失败")
            for name, expected in _dashboard(kind, records, source).items():
                path = root / name
                if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
                    raise ValueError(f"记录校验通过，{name} 缺失或过期。请核对原件后运行 export-dashboard")
            state["dashboard_current"] = True
        elif cmd == "export":
            _snapshot(kind, records, sources, args.output, state)
    return state


def main(kind, argv=None):
    label = {"factor": "因子", "strategy": "策略"}[kind]
    cli = argparse.ArgumentParser(description=f"个人{label}库。离线登记和查阅，不晋升正式研究资产。")
    tasks = cli.add_subparsers(dest="command", required=True)
    demo = tasks.add_parser("demo-source", help="创建完整的合成报表输入样例")
    demo.add_argument("--out", type=Path, required=True, help="新的样例目录")
    render = tasks.add_parser("render", help="不建库，直接从报表清单、快照或记录生成原版报表")
    render.add_argument("--input", type=Path, required=True, help="report.json、输入目录、快照或个人记录")
    render.add_argument("--out", type=Path, required=True, help="尚不存在的输出目录")
    render.add_argument("--version", help="恢复快照内指定的全库版本，默认最新")
    for name, help_text in (
        ("init", "初始化空目录和离线看板"), ("add", "登记个人记录、全库清单或恢复快照"),
        ("list", "列出记录索引"), ("show", "按标识和版本查看完整记录"),
        ("validate", "校验结构化记录及看板一致性"), ("export", "导出可迁移 JSON 快照"),
        ("export-dashboard", "从库重新生成 HTML 和配套表格"),
    ):
        cmd = tasks.add_parser(name, help=help_text)
        cmd.add_argument("--library", type=Path, required=True, help="此个人库专用目录")
        if name == "add":
            cmd.add_argument("--input", type=Path, required=True, help="report.json、输入目录、JSON 记录、快照或 CSV")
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
    except (OSError, ValueError, TypeError, KeyError, IndexError, ImportError, OverflowError, csv.Error, sqlite3.Error) as exc:
        print(f"{kind}_library: {exc}", file=sys.stderr)
        return 2
