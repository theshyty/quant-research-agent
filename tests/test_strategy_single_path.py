"""单一收益路径贯通诊断、登记、快照与原版看板。全部使用合成数据。"""
import json

import numpy as np
import pandas as pd
import pytest

from engine import strategy_eval, strategy_library
from engine.personal_library import _digest, _normalize


def report(duplicate=False):
    days = pd.bdate_range("2031-01-02", periods=125).strftime("%Y-%m-%d")
    values = .0005 + .0001 * np.sin(np.arange(len(days)))
    trials = pd.DataFrame({"A": values}, index=days)
    if duplicate:
        trials["copy"] = trials.A
    result = strategy_eval.diagnose(trials, dict.fromkeys(trials, "candidate"), "A",
                                    benchmark=pd.Series(.0015, index=days),
                                    benchmark_name="Synthetic benchmark", version="v9.3")
    result["synthetic_only"] = True
    return result


def normalized(value, **changes):
    row = {"id": "single", "version": "1", "name": "合成单候选", "rules": "仅验证结果流转",
           "report": value, "hashes": {"report": _digest(value)}, **changes}
    return _normalize("strategy", row)


@pytest.mark.parametrize("duplicate", [False, True])
def test_single_path_probabilities_and_counts_remain_distinct(duplicate):
    value = report(duplicate)
    row = normalized(value)
    assert row["report"]["pbo_cscv"]["pbo"] is None
    assert value["N_eff"] == 1 and value["n_candidates"] == (2 if duplicate else 1)
    assert value["pbo_cscv"]["prob_oos_loss"] == 1
    assert value["pbo_cscv"]["prob_absolute_loss"] == 0
    assert value["F2"] is True and value["input_days"] == value["pbo_cscv"]["used_days"] == 125
    assert row["benchmark"] == "Synthetic benchmark"


@pytest.mark.parametrize("issue", ["pbo_zero", "missing_reason", "wrong_map", "wrong_count", "wrong_neff", "absolute_f2", "trimmed", "wrong_version"])
def test_inconsistent_single_path_report_is_rejected(issue):
    value = report()
    if issue == "pbo_zero":
        value["pbo_cscv"]["pbo"] = 0.
    elif issue == "missing_reason":
        value["pbo_cscv"].pop("pbo_unavailable_reason")
    elif issue == "wrong_map":
        value["path_map"] = {"A": "missing"}
    elif issue == "wrong_count":
        value["pbo_cscv"]["n_trials"] = 2
    elif issue == "wrong_neff":
        value["N_eff"] = 1.5
    elif issue == "absolute_f2":
        value["F2"] = False
    elif issue == "trimmed":
        value["pbo_cscv"]["used_days"] -= 1
        value["dsr"]["n_obs"] -= 1
    else:
        value["statistics_version"] = "unknown"
    with pytest.raises(ValueError):
        normalized(value)


def test_old_and_new_snapshots_preserve_versions_hashes_and_dashboard(tmp_path, capsys):
    def call(folder, command, *args):
        capsys.readouterr()
        assert strategy_library.main([command, "--library", str(folder), *map(str, args)]) == 0
        return json.loads(capsys.readouterr().out)

    new = report(duplicate=True)
    days = pd.bdate_range("2030-01-02", periods=120).strftime("%Y-%m-%d")
    rng = np.random.default_rng(117)
    trials = pd.DataFrame(rng.normal(.0002, .01, (120, 2)), index=days, columns=["A", "B"])
    old = strategy_eval.diagnose(trials, {"A": "candidate", "B": "candidate"}, "A", version="v9.2")
    old.pop("statistics_version")  # 模拟 v5/v6 未显式标版本的原结果。
    rows = []
    for ident, value in [("legacy", old), ("new", new)]:
        filename = ident + ".json"
        (tmp_path / filename).write_text(json.dumps(value), encoding="utf-8")
        row = {"id": ident, "version": "1", "name": ident, "rules": "合成复核",
               "synthetic": True, "report_file": filename}
        if ident == "new":
            row["statistics_version"] = "v9.3"
        rows.append(row)
    source = tmp_path / "records.json"
    source.write_text(json.dumps(rows), encoding="utf-8")
    library = tmp_path / "library"
    call(library, "init")
    assert call(library, "add", "--input", source)["count"] == 2
    snapshot = tmp_path / "snapshot.json"
    original = call(library, "export", "--output", snapshot)
    saved = json.loads(snapshot.read_bytes())
    legacy = next(item for item in saved["records"] if item["id"] == "legacy")
    assert "statistics_version" not in legacy and "statistics_version" not in legacy["report"]
    assert legacy["hashes"]["report"] == _digest(old)
    restored = tmp_path / "restored"
    call(restored, "init")
    assert call(restored, "add", "--input", snapshot)["count"] == 2
    assert call(restored, "export", "--output", tmp_path / "again.json")["sha256"] == original["sha256"]
    assert (restored / "dashboard.html").read_bytes() == (library / "dashboard.html").read_bytes()
    page = (library / "dashboard.html").read_text(encoding="utf-8")
    data = json.loads(page.split('<script id="data" type="application/json">')[1].split('</script>')[0])
    personal = {item["personal"]["id"]: item["personal"] for item in data["strategies"]}
    assert personal["new"]["pbo"] is None and personal["new"]["pbo_unavailable_reason"] == "single_unique_path"
    assert personal["new"]["prob_absolute_loss"] == 0 and personal["new"]["prob_oos_loss"] == 1
    assert personal["legacy"]["statistics_version"] == "v9.2" and personal["legacy"]["legacy_unversioned"]
    assert personal["legacy"]["n_unique_paths"] is None and personal["legacy"]["n_rank_candidates"] == 2
