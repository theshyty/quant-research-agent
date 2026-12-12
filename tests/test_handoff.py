"""合成输入覆盖交接结果与必要拒绝路径；不读取行情或私有研究工件。"""

from hashlib import sha256
import json

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from engine import handoff


@pytest.fixture
def inputs(tmp_path):
    frame = pd.DataFrame({
        "signal_date": ["2024-01-08", "2024-01-09"], "sid": ["000001", "000002"],
        "scope_id": [None, None], "score": [0.25, -0.5], "horizon": [5, 5],
        "available_at": ["2024-01-08T16:00:00+08:00", "2024-01-09T16:00:00+08:00"],
        "earliest_use_at": ["2024-01-09T09:30:00+08:00", "2024-01-10T09:30:00+08:00"],
    })
    manifest = {
        "schema_version": "v9", "delivery_id": "synthetic-example", "view_version": "synthetic-v1",
        "view_sha256": "a" * 64, "factor_ids": ["synthetic-score-v1"], "bucket": "alpha_rank",
        "lifecycle_status": "synthetic", "pit_status": "not_certified",
        "seen_range": ["2024-01-02", "2024-01-05"],
        "supported_use": ["development", "independent_validation"], "direction": 1,
    }
    source, metadata = tmp_path / "input.csv", tmp_path / "input_manifest.json"
    frame.to_csv(source, index=False)
    metadata.write_text(json.dumps(manifest), encoding="utf-8")
    return frame, manifest, source, metadata


def _rewrite_inputs(inputs, frame=None, manifest=None):
    original_frame, original_manifest, source, metadata = inputs
    (original_frame if frame is None else frame).to_csv(source, index=False)
    metadata.write_text(json.dumps(original_manifest if manifest is None else manifest), encoding="utf-8")


def _recalculate_checksums(bundle):
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["predictions_sha256"] = sha256((bundle / "predictions.parquet").read_bytes()).hexdigest()
    manifest.pop("manifest_sha256")
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    manifest["manifest_sha256"] = sha256(encoded).hexdigest()
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_pack_verify_read_preserves_security_ids_and_contract(inputs, tmp_path):
    frame, manifest, source, metadata = inputs
    original = source.read_bytes()
    bundle = tmp_path / "delivery"
    packed = handoff.pack(source, metadata, bundle)
    checks = dict(expected_view_version="synthetic-v1", expected_view_sha256="a" * 64,
                  purpose="independent_validation", test_start="2024-01-08", test_end="2024-01-09")
    report = handoff.verify(bundle, **checks)
    received = handoff.read(bundle, **checks)
    assert packed["status"] == "packed"
    assert report["status"] == "file_checks_passed" and report["seen_overlap"] is False
    assert report["research_authorization"] is False
    assert received["sid"].tolist() == ["000001", "000002"]
    assert received["score"].dtype == np.float32
    np.testing.assert_array_equal(received["score"], frame["score"].astype(np.float32))
    assert received.attrs["handoff_verification"] == report
    assert source.read_bytes() == original
    artifact = pq.ParquetFile(bundle / "predictions.parquet")
    assert pa.types.is_float32(artifact.schema_arrow.field("score").type)
    assert all(artifact.metadata.row_group(0).column(i).compression == "ZSTD"
               for i in range(artifact.metadata.row_group(0).num_columns))
    note = (bundle / "交付说明.md").read_text(encoding="utf-8")
    assert "反馈模板" in note and "不能认证发送方" in note


@pytest.mark.parametrize("kind", ["column", "manifest"])
def test_missing_required_field_is_rejected_before_output(inputs, tmp_path, kind):
    frame, manifest, source, metadata = inputs
    if kind == "column":
        frame = frame.drop(columns="score")
    else:
        manifest.pop("view_sha256")
    _rewrite_inputs(inputs, frame=frame, manifest=manifest)
    with pytest.raises(handoff.HandoffError, match="缺字段"):
        handoff.pack(source, metadata, tmp_path / "delivery")
    assert not (tmp_path / "delivery").exists()


def test_file_and_manifest_tampering_fail(inputs, tmp_path):
    _, _, source, metadata = inputs
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    path = bundle / "predictions.parquet"
    with path.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(handoff.HandoffError, match="predictions_sha256"):
        handoff.verify(bundle)
    other = tmp_path / "other"
    handoff.pack(source, metadata, other)
    manifest_path = other / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["seen_range"] = ["2020-01-01", "2020-01-02"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="manifest_sha256"):
        handoff.verify(other)


def test_test_window_overlap_is_inclusive_and_cli_exits_nonzero(inputs, tmp_path, capsys):
    _, _, source, metadata = inputs
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    with pytest.raises(handoff.HandoffError, match="重叠"):
        handoff.verify(bundle, test_start="2024-01-05", test_end="2024-01-09")
    assert handoff.main(["verify", "--bundle", str(bundle), "--test-start", "2024-01-05",
                         "--test-end", "2024-01-09"]) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "rejected"
    assert handoff.verify(bundle, purpose="development")["seen_overlap"] is None


@pytest.mark.parametrize("market", [False, True])
def test_duplicate_security_and_market_keys_fail(inputs, tmp_path, market):
    frame, _, source, metadata = inputs
    frame = pd.concat([frame.iloc[[0]], frame.iloc[[0]]], ignore_index=True)
    if market:
        frame["sid"], frame["scope_id"] = None, "market-all"
    _rewrite_inputs(inputs, frame=frame)
    with pytest.raises(handoff.HandoffError, match="重复主键"):
        handoff.pack(source, metadata, tmp_path / "delivery")


def test_market_scope_and_horizon_selection(inputs, tmp_path):
    frame, _, source, metadata = inputs
    frame["sid"], frame["scope_id"] = None, "market-all"
    _rewrite_inputs(inputs, frame=frame)
    bundle = tmp_path / "market"
    handoff.pack(source, metadata, bundle)
    received = handoff.read(bundle, scope_id="market-all", horizon=5,
                            start="2024-01-08", end="2024-01-08", use_at="2024-01-09T09:30:00+08:00")
    assert received["sid"].isna().all() and len(received) == 1
    assert received.attrs["handoff_verification"]["market_rows"] == 1
    with pytest.raises(handoff.HandoffError, match="没有预测"):
        handoff.read(bundle, sid="000001")


@pytest.mark.parametrize("change, message", [
    ("missing_scope", "scope_id"), ("direction", "direction"), ("negative_horizon", "horizon"),
    ("nonfinite_score", "有限"), ("naive_clock", "UTC"), ("early_use", "earliest_use_at"),
    ("future_signal", "signal_date"), ("extra_label", "未约定字段"),
])
def test_invalid_contract_values_fail(inputs, tmp_path, change, message):
    frame, manifest, source, metadata = inputs
    if change == "missing_scope":
        frame["sid"] = None
    elif change == "direction":
        manifest["direction"] = -1
    elif change == "negative_horizon":
        frame.loc[0, "horizon"] = -1
    elif change == "nonfinite_score":
        frame.loc[0, "score"] = np.inf
    elif change == "naive_clock":
        frame.loc[0, "available_at"] = "2024-01-08T16:00:00"
    elif change == "early_use":
        frame.loc[0, "earliest_use_at"] = "2024-01-08T15:00:00+08:00"
    elif change == "future_signal":
        frame.loc[0, "signal_date"] = "2024-01-09"
    else:
        frame["future_return"] = 0.1
    _rewrite_inputs(inputs, frame=frame, manifest=manifest)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.pack(source, metadata, tmp_path / "delivery")


@pytest.mark.parametrize("checks, message", [
    ({"expected_view_version": "other"}, "view_version"),
    ({"expected_view_sha256": "b" * 64}, "view_sha256"),
    ({"purpose": "live_trading"}, "supported_use"),
    ({"test_start": "2024-01-08"}, "同时"),
    ({"start": "2024-01-01"}, "日期范围"),
    ({"horizon": 10}, "没有预测"),
    ({"use_at": "2024-01-09T09:30:00+08:00"}, "早于"),
])
def test_receiver_constraints_are_enforced(inputs, tmp_path, checks, message):
    _, _, source, metadata = inputs
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.verify(bundle, **checks)


def test_missing_seen_evidence_is_visible_and_blocks_test(inputs, tmp_path):
    _, manifest, source, metadata = inputs
    manifest["seen_range"] = None
    _rewrite_inputs(inputs, manifest=manifest)
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    report = handoff.verify(bundle)
    assert report["seen_overlap"] is None
    assert any("seen_range 未知" in warning for warning in report["warnings"])
    with pytest.raises(handoff.HandoffError, match="seen_range 未知"):
        handoff.read(bundle, test_start="2024-01-08", test_end="2024-01-09")


@pytest.mark.parametrize("encoding", ["float64", "snappy"])
def test_actual_parquet_encoding_is_checked_even_with_new_checksums(inputs, tmp_path, encoding):
    _, _, source, metadata = inputs
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    path = bundle / "predictions.parquet"
    frame = pd.read_parquet(path)
    if encoding == "float64":
        frame["score"] = frame["score"].astype(np.float64)
    frame.to_parquet(path, index=False, compression="snappy" if encoding == "snappy" else "zstd")
    _recalculate_checksums(bundle)
    with pytest.raises(handoff.HandoffError, match="float32|zstd"):
        handoff.verify(bundle)


def test_parquet_numeric_security_ids_are_not_silently_repaired(inputs, tmp_path):
    frame, _, _, metadata = inputs
    frame["sid"] = [1, 2]
    path = tmp_path / "numeric_ids.parquet"
    frame.to_parquet(path, index=False)
    with pytest.raises(handoff.HandoffError, match="前导零"):
        handoff.pack(path, metadata, tmp_path / "delivery")


def test_parquet_input_round_trip(inputs, tmp_path):
    frame, _, _, metadata = inputs
    source = tmp_path / "input.parquet"
    frame.to_parquet(source, index=False)
    bundle = tmp_path / "delivery"
    handoff.pack(source, metadata, bundle)
    received = handoff.read(bundle)
    assert received["sid"].tolist() == frame["sid"].tolist()
    np.testing.assert_array_equal(received["score"], frame["score"].astype(np.float32))


def test_demo_and_read_cli_do_not_overwrite(tmp_path, capsys):
    root = tmp_path / "demo"
    assert handoff.main(["demo", "--out", str(root)]) == 0
    demo_report = json.loads(capsys.readouterr().out)
    assert demo_report["synthetic_only"] is True
    output = tmp_path / "selected.csv"
    args = ["read", "--bundle", str(root / "bundle"), "--sid", "000001", "--output", str(output)]
    assert handoff.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rows_selected"] == 2
    assert pd.read_csv(output, dtype={"sid": str})["sid"].tolist() == ["000001", "000001"]
    before = output.read_bytes()
    assert handoff.main(args) == 2
    capsys.readouterr()
    assert output.read_bytes() == before
    with pytest.raises(FileExistsError):
        handoff.demo(root)


@pytest.mark.parametrize("column", ["score", "horizon"])
def test_flags_cannot_be_used_as_scores_or_horizons(inputs, tmp_path, column):
    frame, _, source, metadata = inputs
    frame[column] = True
    _rewrite_inputs(inputs, frame=frame)
    with pytest.raises(handoff.HandoffError, match=column):
        handoff.pack(source, metadata, tmp_path / "bundle")


def test_ambiguous_seen_range_is_rejected(inputs, tmp_path):
    _, manifest, source, metadata = inputs
    metadata.write_text('{"seen_range":null,' + json.dumps(manifest)[1:], encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="seen_range"):
        handoff.pack(source, metadata, tmp_path / "bundle")
