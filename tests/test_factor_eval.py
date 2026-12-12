"""独立因子入口的合成契约测试，不读取任何行情或数据库。"""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from engine.factor_eval import demo_input, evaluate_factor, read_input, write_result


@pytest.fixture
def sample():
    return pd.DataFrame({
        "signal_date": ["2024-01-02"] * 4 + ["2024-01-03"] * 4 + ["2024-01-04"] * 4,
        "sid": ["000001", "000002", "000003", "000004"] * 3,
        "score": [1.0, 2.0, 3.0, 4.0] * 3,
        "label": [0.01, 0.02, 0.03, 0.04, 0.04, 0.03, 0.02, 0.01] + [np.nan] * 4,
    })


def test_ic_group_means_and_missing_date_are_preserved(sample):
    original = sample.copy(deep=True)
    result = evaluate_factor(sample.iloc[::-1], horizon=5, direction=1, groups=2)
    np.testing.assert_allclose(result.daily_ic["ic"], [1, -1, np.nan], equal_nan=True)
    assert result.daily_ic["common"].tolist() == [4, 4, 0]
    np.testing.assert_allclose(result.group_returns["group_1"], [.015, .035, np.nan], equal_nan=True)
    np.testing.assert_allclose(result.group_returns["group_2"], [.035, .015, np.nan], equal_nan=True)
    np.testing.assert_allclose(result.group_returns["high_minus_low"], [.02, -.02, np.nan], equal_nan=True)
    assert result.summary["ic"]["n_obs"] == 2
    assert result.summary["ic"]["n_calendar"] == 3
    assert result.summary["ic"]["maxlags"] == 5
    assert result.summary["coverage"]["missing_labels_on_scored_eligible"] == 4
    assert result.group_counts["expected"].tolist() == [2, 2, 2, 2, 2, 2]
    assert result.group_counts["observed"].tolist() == [2, 2, 2, 2, 0, 0]
    pd.testing.assert_frame_equal(sample, original)


def test_direction_applies_to_scores_not_labels(sample):
    result = evaluate_factor(sample, horizon=10, direction=-1, groups=2)
    np.testing.assert_allclose(result.daily_ic["ic"], [-1, 1, np.nan], equal_nan=True)
    np.testing.assert_allclose(result.group_returns["group_1"], [.035, .015, np.nan], equal_nan=True)
    np.testing.assert_allclose(result.group_returns["high_minus_low"], [-.02, .02, np.nan], equal_nan=True)
    assert result.summary["direction"] == -1
    assert result.summary["ic"]["maxlags"] == 10


def test_missing_labels_do_not_reassign_groups(sample):
    frame = sample.iloc[:4].copy()
    frame.loc[2, "label"] = np.nan
    result = evaluate_factor(frame, horizon=1, direction=1, groups=2)
    assert result.group_counts["expected"].tolist() == [2, 2]
    assert result.group_counts["observed"].tolist() == [2, 1]
    assert result.group_returns["group_1"].iloc[0] == pytest.approx(.015)
    assert result.group_returns["group_2"].iloc[0] == pytest.approx(.04)
    assert result.daily_ic["common"].iloc[0] == 3


def test_eligibility_and_missing_scores_define_common_sample(sample):
    frame = sample.iloc[:4].copy()
    frame["eligible"] = [True, True, False, True]
    frame.loc[0, "score"] = np.nan
    result = evaluate_factor(frame, horizon=5, direction=1, groups=2)
    assert result.daily_ic["eligible"].iloc[0] == 3
    assert result.daily_ic["natural_scores"].iloc[0] == 2
    assert result.daily_ic["natural_labels"].iloc[0] == 3
    assert result.daily_ic["common"].iloc[0] == 2
    assert result.group_counts["expected"].tolist() == [1, 1]
    assert result.group_returns["group_1"].iloc[0] == pytest.approx(.02)
    assert result.group_returns["group_2"].iloc[0] == pytest.approx(.04)


def test_constant_scores_report_undefined_ic(sample):
    frame = sample.copy()
    frame["score"] = 1.0
    result = evaluate_factor(frame, horizon=5, direction=1, groups=2)
    assert result.daily_ic["ic"].isna().all()
    assert result.summary["ic"]["mean"] is None
    assert result.summary["ic"]["hac_t"] is None
    assert result.summary["coverage"]["dates_with_ic"] == 0


@pytest.mark.parametrize("column,value,message", [
    ("signal_date", "2024-02-30", "signal_date"),
    ("signal_date", "2024-01-02 00:00:00", "signal_date"),
    ("signal_date", 20240102, "signal_date"),
    ("signal_date", None, "signal_date"),
    ("sid", 1, "前导零"),
    ("sid", " 000001", "sid"),
    ("sid", "", "sid"),
    ("score", float("inf"), "无穷"),
    ("label", float("-inf"), "无穷"),
    ("score", "not-a-number", "score"),
    ("label", True, "label"),
    ("score", 1 + 2j, "score"),
    ("eligible", .5, "eligible"),
    ("eligible", None, "eligible"),
    ("eligible", "unknown", "eligible"),
])
def test_rejects_invalid_values(sample, column, value, message):
    frame = sample.copy()
    if column not in frame:
        frame[column] = True
    frame[column] = frame[column].astype(object)
    frame.at[0, column] = value
    with pytest.raises(ValueError, match=message):
        evaluate_factor(frame, horizon=5, direction=1, groups=2)


@pytest.mark.parametrize("parameter,value,message", [
    ("horizon", 0, "horizon"), ("horizon", True, "horizon"),
    ("horizon", 5.0, "horizon"), ("direction", 0, "direction"),
    ("direction", True, "direction"), ("direction", 1.0, "direction"),
    ("groups", 1, "groups"), ("groups", False, "groups"),
])
def test_rejects_invalid_parameters(sample, parameter, value, message):
    options = {"horizon": 5, "direction": 1, "groups": 2}
    options[parameter] = value
    with pytest.raises(ValueError, match=message):
        evaluate_factor(sample, **options)


@pytest.mark.parametrize("case", ["missing_labels", "no_eligible", "missing_scores"])
def test_no_evaluable_labels_are_not_zero_performance(sample, case):
    frame = sample.copy()
    if case == "missing_labels":
        frame["label"] = np.nan
    elif case == "no_eligible":
        frame["eligible"] = False
    else:
        frame["score"] = np.nan
    with pytest.raises(ValueError, match="不会生成绩效结果"):
        evaluate_factor(frame, horizon=5, direction=1)


def test_rejects_duplicate_keys_and_missing_columns(sample):
    with pytest.raises(ValueError, match="主键"):
        evaluate_factor(pd.concat([sample, sample.iloc[:1]]), horizon=5, direction=1)
    with pytest.raises(ValueError, match="缺少字段"):
        evaluate_factor(sample.drop(columns="label"), horizon=5, direction=1)
    with pytest.raises(ValueError, match="没有记录"):
        evaluate_factor(sample.iloc[:0], horizon=5, direction=1)


def test_rejects_timezone_or_intraday_date(sample):
    frame = sample.copy()
    frame["signal_date"] = pd.to_datetime(frame["signal_date"]).dt.tz_localize("UTC")
    with pytest.raises(ValueError, match="时区"):
        evaluate_factor(frame, horizon=5, direction=1)
    frame["signal_date"] = frame["signal_date"].dt.tz_localize(None) + pd.Timedelta(hours=1)
    with pytest.raises(ValueError, match="日内时钟"):
        evaluate_factor(frame, horizon=5, direction=1)


def test_rejects_numeric_overflow(sample):
    frame = sample.iloc[:4].copy()
    frame["label"] = 1e308
    with pytest.raises(ValueError, match="溢出"):
        evaluate_factor(frame, horizon=5, direction=1, groups=2)


def test_csv_parquet_preserve_identifiers_and_equivalent_results(sample, tmp_path):
    csv_path, parquet_path = tmp_path / "input.csv", tmp_path / "input.parquet"
    sample.to_csv(csv_path, index=False)
    sample.to_parquet(parquet_path, index=False)
    csv_frame, parquet_frame = read_input(csv_path), read_input(parquet_path)
    assert csv_frame["sid"].iloc[0] == parquet_frame["sid"].iloc[0] == "000001"
    left = evaluate_factor(csv_frame, horizon=5, direction=1, groups=2)
    right = evaluate_factor(parquet_frame, horizon=5, direction=1, groups=2)
    pd.testing.assert_frame_equal(left.daily_ic, right.daily_ic)
    pd.testing.assert_frame_equal(left.group_returns, right.group_returns)
    assert left.summary == right.summary


def test_csv_does_not_treat_security_na_as_missing(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text("signal_date,sid,score,label\n2024-01-02,NA,1,0.01\n2024-01-02,000001,2,0.02\n", encoding="utf-8")
    frame = read_input(path)
    assert frame["sid"].tolist() == ["NA", "000001"]
    assert evaluate_factor(frame, horizon=1, direction=1).daily_ic["common"].iloc[0] == 2


def test_duplicate_csv_headers_are_rejected(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text("signal_date,sid,score,label,label\n", encoding="utf-8")
    with pytest.raises(ValueError, match="列名"):
        read_input(path)


def test_writer_uses_new_directory_and_json_null(sample, tmp_path):
    result = evaluate_factor(sample, horizon=5, direction=1, groups=2)
    out = tmp_path / "result"
    files = write_result(result, out)
    assert set(files) == {"daily_ic.csv", "group_returns.csv", "group_counts.csv", "summary.json"}
    before = {name: path.read_bytes() for name, path in files.items()}
    json.loads(files["summary.json"].read_text(encoding="utf-8"), parse_constant=lambda v: pytest.fail(v))
    with pytest.raises(FileExistsError, match="不覆盖"):
        write_result(result, out)
    assert before == {name: path.read_bytes() for name, path in files.items()}


def _cli(*args):
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-m", "engine.factor_eval", *map(str, args)],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, encoding="utf-8",
        check=False,
    )


def test_cli_demo_and_replacement_input(tmp_path):
    demo_out, run_out = tmp_path / "demo", tmp_path / "run"
    completed = _cli("demo", "--out", demo_out)
    assert completed.returncode == 0, completed.stderr
    assert (demo_out / "input.csv").is_file()
    demo_summary = json.loads((demo_out / "summary.json").read_text(encoding="utf-8"))
    assert demo_summary["data_origin"] == "synthetic_demo"
    completed = _cli("run", "--input", demo_out / "input.csv", "--horizon", 5,
                     "--direction", 1, "--groups", 3, "--out", run_out)
    assert completed.returncode == 0, completed.stderr
    for name in ("daily_ic.csv", "group_returns.csv", "group_counts.csv"):
        pd.testing.assert_frame_equal(pd.read_csv(demo_out / name), pd.read_csv(run_out / name))
    summary = json.loads((run_out / "summary.json").read_text(encoding="utf-8"))
    assert summary["input"]["rows"] == 288
    assert summary["coverage"]["dates_without_common"] == 2
    assert read_input(demo_out / "input.csv")["sid"].iloc[0] == "000001"


def test_cli_invalid_input_leaves_no_result_directory(sample, tmp_path):
    frame = sample.copy()
    frame["label"] = np.nan
    path, out = tmp_path / "missing.csv", tmp_path / "result"
    frame.to_csv(path, index=False)
    completed = _cli("run", "--input", path, "--horizon", 5, "--direction", 1, "--out", out)
    assert completed.returncode == 2
    assert "不会生成绩效结果" in completed.stderr
    assert not out.exists()


def test_demo_is_deterministic_and_does_not_fill_missing_labels():
    first, second = demo_input(), demo_input()
    pd.testing.assert_frame_equal(first, second)
    assert first["label"].isna().sum() == 26
    assert first["eligible"].eq(False).sum() == 6
