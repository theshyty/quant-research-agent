from copy import deepcopy
from hashlib import sha256
import json
import os
from pickle import UnpicklingError
import subprocess

import numpy as np
import pytest

from engine.archive import models as model_store


def test_linear_ridge_fold_preserves_predictions_and_preprocessing(tmp_path):
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    raw = np.array([[3.0, 60.0], [2.5, 31.0], [5.0, 20.0], [13.0, 50.0]])
    labels = np.array([-1, 0, .5, 2])
    scaler = StandardScaler().fit(raw)
    trained = Ridge(alpha=.3).fit(scaler.transform(raw), labels)
    names = np.array(["反转", "换手"], dtype=object)
    path = model_store.save_linear_fold(
        tmp_path / "models" / "fold01.npz", weights=trained.coef_, intercept=trained.intercept_,
        alpha=trained.alpha, feature_names=names, mean=scaler.mean_, scale=scaler.scale_,
    )
    loaded = model_store.load_linear_fold(path)
    samples = np.array([[5.0, 60.0], [7, 30], [1, 24]])
    scores = ((samples - loaded["mean"]) / loaded["scale"]) @ loaded["weights"] + loaded["intercept"]
    np.testing.assert_allclose(scores, trained.predict(scaler.transform(samples)), rtol=1e-12)
    assert loaded["alpha"].item() == .3 and loaded["feature_names"].tolist() == names.tolist()
    with np.load(path, allow_pickle=False) as data:
        assert all(not data[key].dtype.hasobject for key in data.files)

    alternative = model_store.save_linear_fold(
        path.with_name("fold02.npz"), weights=[1., 2.], intercept=0., lambda_=.2, feature_names=names,
    )
    assert model_store.load_linear_fold(alternative)["lambda"].item() == .2


def test_lightgbm_native_text_preserves_predictions(tmp_path):
    import lightgbm as lgb

    features = np.array([[i, (i * 3) % 7] for i in range(24)], dtype=float)
    target = np.sin(features[:, 0] / 4) + features[:, 1] / 3
    booster = lgb.train(
        {"objective": "regression", "max_depth": 2, "num_leaves": 4, "min_data_in_leaf": 2,
         "num_threads": 1, "verbosity": -1, "seed": 43},
        lgb.Dataset(features, label=target, feature_name=["momentum", "turnover"]), num_boost_round=5,
    )
    path = model_store.save_lgbm_fold(tmp_path / "fold.txt", booster)
    restored = model_store.load_lgbm_fold(path)
    assert path.read_text(encoding="utf-8").startswith("tree")
    assert restored.feature_name() == booster.feature_name()
    np.testing.assert_array_equal(restored.predict(features, num_threads=1), booster.predict(features, num_threads=1))


def test_torch_fold_loads_tensor_weights_only_on_cpu(tmp_path):
    import torch

    torch.manual_seed(43)
    architecture = {"input_size": 2, "hidden_size": 3}

    def make_network(input_size, hidden_size):
        return torch.nn.Sequential(torch.nn.Linear(input_size, hidden_size), torch.nn.ReLU(),
                                   torch.nn.Linear(hidden_size, 1))

    network = make_network(**architecture).eval()
    path = model_store.save_torch_fold(tmp_path / "fold.pth", state_dict=network.state_dict(),
                                       arch_config=architecture, seed=43)
    loaded = model_store.load_torch_fold(path)
    assert (loaded["arch_config"], loaded["seed"]) == (architecture, 43)
    assert all(tensor.device.type == "cpu" for tensor in loaded["state_dict"].values())
    rebuilt = make_network(**loaded["arch_config"]).eval()
    rebuilt.load_state_dict(loaded["state_dict"])
    batch = torch.tensor([[1.0, .2], [.3, .4]])
    with torch.inference_mode():
        torch.testing.assert_close(rebuilt(batch), network(batch), rtol=0, atol=0)

    other = tmp_path / "unsafe-format.pt"
    torch.save(network, other)
    with pytest.raises(UnpicklingError, match="Weights only load failed"):
        model_store.load_torch_fold(other)


@pytest.fixture
def rule_bundle(tmp_path):
    directory = tmp_path / "models"
    config = {"threshold": .85, "quantiles": {"entry": .9}, "ensemble_weights": [.35, .65]}
    artifact = model_store.save_rule_fold(directory / "folds" / "01.json", config)
    assert model_store.load_rule_fold(artifact) == config
    manifest = model_store.write_model_manifest(
        directory, bundle_id="fixture-v9", model_family="规则", factor_list=["F01"],
        universe_spec={"size": "smallcap"}, target_label_spec="H10", preprocessing_spec={"fit": "train"},
        folds=[{"fold_id": "01", "train_start": "2024-01-02", "train_end": "2024-01-31",
                "predict_start": "2024-02-01", "predict_end": "2024-02-29", "seed": 43, "hyperparams": {},
                "model_type": "rule", "artifact_relpath": "folds/01.json"}],
    )
    return directory, artifact, manifest


def _replace_manifest(bundle_dir, manifest):
    manifest = deepcopy(manifest)
    manifest.pop("manifest_sha256")
    canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    manifest["manifest_sha256"] = sha256(canonical).hexdigest()
    (bundle_dir / model_store.MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def test_rule_bundle_manifest_and_cli(rule_bundle, capsys):
    directory, artifact, manifest = rule_bundle
    assert manifest["schema"] == "v9_model_bundle_v1"
    fold = manifest["folds"][0]
    assert fold["size_bytes"] == manifest["total_size_bytes"] == artifact.stat().st_size
    assert fold["sha256"] == sha256(artifact.read_bytes()).hexdigest()
    assert model_store.verify_model_bundle(directory) == manifest
    args = ["--model-dir", str(directory)]
    assert model_store.main(["verify", *args]) == 0
    assert "1 折" in capsys.readouterr().out
    assert model_store.main(["inspect", *args]) == 0
    assert json.loads(capsys.readouterr().out) == manifest


def test_block_parameter_sha256_tampering(rule_bundle):
    directory, artifact, manifest = rule_bundle
    content = artifact.read_bytes()
    artifact.write_bytes(content.replace(b"0.85", b"0.95"))
    assert artifact.stat().st_size == manifest["total_size_bytes"]
    with pytest.raises(ValueError, match="参数 SHA256"):
        model_store.verify_model_bundle(directory)


def test_block_manifest_sha256_tampering(rule_bundle):
    directory, _, manifest = rule_bundle
    manifest["model_family"] = "其他规则"
    (directory / model_store.MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest_sha256"):
        model_store.verify_model_bundle(directory)


@pytest.mark.parametrize("train_end", ["2024-02-01", "2024-02-02"])
def test_block_fold_causality_even_when_manifest_is_resigned(rule_bundle, train_end):
    directory, _, manifest = rule_bundle
    manifest["folds"][0]["train_end"] = train_end
    _replace_manifest(directory, manifest)
    with pytest.raises(ValueError, match="因果顺序"):
        model_store.verify_model_bundle(directory)


def test_block_bundle_above_size_budget(rule_bundle):
    directory, _, manifest = rule_bundle
    manifest_size = (directory / model_store.MANIFEST_NAME).stat().st_size
    bundle_size = manifest_size + manifest["total_size_bytes"]
    assert model_store.verify_model_bundle(directory, max_mb=bundle_size / model_store.MIB) == manifest
    with pytest.raises(ValueError, match="体积超过"):
        model_store.verify_model_bundle(directory, max_mb=(bundle_size - 1) / model_store.MIB)


@pytest.mark.parametrize("unsafe", ["../01.json", "C:/outside.json", "folds\\01.json", "folds/../01.json",
                                   "folds/01.json:other.json"])
def test_block_artifact_path_escape(rule_bundle, unsafe):
    directory, _, manifest = rule_bundle
    manifest["folds"][0]["artifact_relpath"] = unsafe
    _replace_manifest(directory, manifest)
    with pytest.raises(ValueError, match="POSIX 相对路径"):
        model_store.verify_model_bundle(directory)


def test_block_unlisted_files_and_junctions(tmp_path, rule_bundle):
    directory, _, _ = rule_bundle
    unlisted = directory / "feature_matrix.parquet"
    unlisted.write_bytes(b"not a model")
    with pytest.raises(ValueError, match="清单外文件"):
        model_store.verify_model_bundle(directory)
    unlisted.rename(tmp_path / unlisted.name)

    elsewhere = tmp_path / "outside"
    elsewhere.mkdir()
    link = directory / "linked_features"
    try:
        link.symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(link), str(elsewhere)], check=True, capture_output=True)
    with pytest.raises(ValueError, match="符号链接或联接点"):
        model_store.verify_model_bundle(directory)
    with pytest.raises(ValueError, match="符号链接或联接点"):
        model_store.model_bundle_files(link)
