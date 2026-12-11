"""保存 v9 冻结折的轻量参数，并核验模型包的时间和文件完整性。"""

from __future__ import annotations

import argparse
from collections import OrderedDict
from datetime import date
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
from tempfile import NamedTemporaryFile

import numpy as np


MANIFEST_NAME = "model_manifest.json"
SCHEMA = "v9_model_bundle_v1"
MIB = 1024 ** 2
_EXTENSIONS = {"linear": {".npz"}, "lgbm": {".txt", ".lgb"}, "torch": {".pt", ".pth"}, "rule": {".json"}}
_FOLD_FIELDS = ("fold_id", "train_start", "train_end", "predict_start", "predict_end",
                "seed", "hyperparams", "model_type", "artifact_relpath")


def _plain_stat(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"模型路径拒绝符号链接或联接点：{path}")
    return info


def _plain_directory(path, *, create=False):
    path = Path(path).absolute()
    if ".." in path.parts or path == Path(path.anchor):
        raise ValueError(f"模型目录须指向明确的子目录：{path}")
    for component in (*reversed(path.parents), path):
        if create and not component.exists():
            component.mkdir(exist_ok=True)
        if not stat.S_ISDIR(_plain_stat(component).st_mode):
            raise ValueError(f"模型路径包含非普通目录：{component}")
    return path


def _model_files(root):
    files = {}
    directories = [root]
    while directories:
        for path in directories.pop().iterdir():
            info = _plain_stat(path)
            if stat.S_ISDIR(info.st_mode):
                directories.append(path)
            elif stat.S_ISREG(info.st_mode):
                files[path.relative_to(root).as_posix()] = path
            else:
                raise ValueError(f"模型包包含非常规文件：{path}")
    return files


def model_bundle_files(model_dir) -> dict[str, Path]:
    """扫描目录内的普通文件，拒绝路径组件或后代里的链接及联接点。"""
    return _model_files(_plain_directory(model_dir))


def _portable_relpath(value):
    if not isinstance(value, str) or any(
        not part or part in {".", ".."} or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
        or any(ch in '<>:"\\|?*' or ord(ch) < 32 for ch in part)
        for part in value.split("/")
    ):
        raise ValueError(f"artifact_relpath 必须为包内的 POSIX 相对路径：{value!r}")
    return value


def _artifact(path, model_type, *, writing=False):
    path = Path(path)
    _portable_relpath(path.name)
    if path.suffix.casefold() not in _EXTENSIONS[model_type] or path.name.casefold() == MANIFEST_NAME:
        raise ValueError(f"{model_type} 参数文件扩展名或文件名不合法：{path.name}")
    path = _plain_directory(path.parent, create=writing) / path.name
    try:
        info = _plain_stat(path)
    except FileNotFoundError:
        if not writing:
            raise
    else:
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"模型参数须为普通文件：{path}")
    return path


def _write_atomic(path, writer, *, staging_dir=None):
    # 同卷替换，失败时保留原文件，并回收本次创建的临时文件。
    with NamedTemporaryFile(dir=staging_dir or path.parent, prefix=f".{path.name}.", suffix=".tmp",
                            delete=False) as stream:
        stage = Path(stream.name)
    try:
        writer(stage)
        stage.replace(path)
    except BaseException as error:
        if stage.exists():
            from engine.archive.recycle import recycle_path

            try:
                recycle_path(stage)
            except (OSError, ValueError, RuntimeError) as exc:
                raise OSError(f"{error}；参数暂存仍在 {stage}（回收失败：{exc}）") from error
        raise
    return path


def _json_bytes(value, *, canonical=False):
    options = {"sort_keys": True, "separators": (",", ":")} if canonical else {"indent": 2}
    return json.dumps(value, ensure_ascii=False, allow_nan=False, **options).encode("utf-8")


def _object_without_duplicate_keys(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"JSON 包含重复字段：{key}")
        value[key] = item
    return value


def _read_json_object(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object_without_duplicate_keys)
    if not isinstance(value, dict):
        raise ValueError(f"文件须为 JSON 对象：{path}")
    _json_bytes(value, canonical=True)
    return value


def _numeric_array(values, name):
    array = np.asarray(values)
    if array.dtype.kind not in "iuf" or not np.isfinite(array).all():
        raise ValueError(f"{name} 必须为有限数值")
    return array


def _linear_payload(weights, intercept, feature_names, alpha, lambda_, mean, scale):
    weights = _numeric_array(weights, "weights")
    intercept = _numeric_array(intercept, "intercept")
    names = np.asarray(feature_names, dtype=object)
    if (names.ndim != 1 or not len(names) or any(not isinstance(name, str) or not name.strip() for name in names)
            or len(set(names)) != len(names)):
        raise ValueError("feature_names 必须是有序且唯一的非空名称")
    if (weights.ndim not in (1, 2) or not weights.size or weights.shape[-1] != len(names)
            or (intercept.ndim != 0 and intercept.shape != weights.shape[:-1])):
        raise ValueError("weights、intercept 与 feature_names 形状不一致")
    payload = {"weights": weights, "intercept": intercept, "feature_names": names.astype(str)}
    if alpha is None and lambda_ is None:
        raise ValueError("线性折须声明 alpha 或 lambda，未正则化时填写 0")
    for key, value in (("alpha", alpha), ("lambda", lambda_), ("mean", mean), ("scale", scale)):
        if value is not None:
            array = _numeric_array(value, key)
            if key in {"alpha", "lambda"}:
                if array.ndim != 0 or array < 0:
                    raise ValueError(f"{key} 必须为非负标量")
            elif array.shape != names.shape or (key == "scale" and (array <= 0).any()):
                raise ValueError(f"{key} 必须与特征对齐，scale 须大于 0")
            payload[key] = array
    return payload


def save_linear_fold(path, *, weights, intercept, feature_names, alpha=None, lambda_=None, mean=None, scale=None) -> Path:
    """保存线性系数、特征顺序、正则强度和可选的训练折标准化常数。"""
    payload = _linear_payload(weights, intercept, feature_names, alpha, lambda_, mean, scale)
    path = _artifact(path, "linear", writing=True)

    def write(stage):
        with stage.open("wb") as stream:
            np.savez(stream, **payload)

    return _write_atomic(path, write)


def load_linear_fold(path) -> dict:
    """返回全部训练参数，正则强度保存在 alpha 或 lambda 键下。"""
    with np.load(_artifact(path, "linear"), allow_pickle=False) as data:
        return _linear_payload(data["weights"], data["intercept"], data["feature_names"],
                               data.get("alpha"), data.get("lambda"), data.get("mean"), data.get("scale"))


def save_lgbm_fold(path, booster) -> Path:
    """用原生文本保存 Booster（经 Python UTF-8 写入，避免 Windows 中文路径下 C++ ofstream 失败）。"""
    path = _artifact(path, "lgbm", writing=True)
    text = getattr(booster, "booster_", booster).model_to_string()
    return _write_atomic(path, lambda stage: stage.write_text(text, encoding="utf-8"))


def load_lgbm_fold(path):
    from lightgbm import Booster

    return Booster(model_str=_artifact(path, "lgbm").read_text(encoding="utf-8"))


def save_torch_fold(path, *, state_dict, arch_config, seed) -> Path:
    """只保存 CPU 权重、JSON 网络结构和随机种子。"""
    import torch

    if (not isinstance(state_dict, dict) or any(not isinstance(key, str) or not torch.is_tensor(value)
                                                for key, value in state_dict.items())
            or not isinstance(arch_config, dict) or type(seed) is not int):
        raise ValueError("PyTorch 折须提供张量 state_dict、对象 arch_config 与整数 seed")
    path = _artifact(path, "torch", writing=True)
    # 克隆会切断切片与原张量共享的底层存储，避免保存权重之外的数据。
    weights = OrderedDict((key, value.detach().cpu().clone()) for key, value in state_dict.items())
    if hasattr(state_dict, "_metadata"):
        weights._metadata = json.loads(_json_bytes(state_dict._metadata))
    result = {"state_dict": weights, "arch_config": json.loads(_json_bytes(arch_config)), "seed": seed}

    def write(stage):
        with stage.open("wb") as stream:
            torch.save(result, stream)

    return _write_atomic(path, write)


def load_torch_fold(path) -> dict:
    """用 weights_only 模式恢复 CPU 参数，模型结构由调用者按 arch_config 构造。"""
    import torch

    result = torch.load(_artifact(path, "torch"), map_location="cpu", weights_only=True)
    if (not isinstance(result, dict) or set(result) != {"state_dict", "arch_config", "seed"}
            or not isinstance(result["arch_config"], dict) or type(result["seed"]) is not int
            or not isinstance(result["state_dict"], dict)
            or any(not isinstance(key, str) or not torch.is_tensor(value)
                   for key, value in result["state_dict"].items())):
        raise ValueError("PyTorch 参数包结构不合法")
    _json_bytes(result["arch_config"])
    return result


def save_rule_fold(path, config) -> Path:
    """保存训练折锁定的阈值、分位点或融合权重。"""
    if not isinstance(config, dict):
        raise ValueError("规则折 config 须为 JSON 对象")
    content = _json_bytes(config) + b"\n"
    return _write_atomic(_artifact(path, "rule", writing=True), lambda target: target.write_bytes(content))


def load_rule_fold(path) -> dict:
    return _read_json_object(_artifact(path, "rule"))


def _check_budget(size_bytes, max_mb):
    if type(max_mb) not in (float, int) or not isfinite(max_mb) or max_mb <= 0:
        raise ValueError("max_mb 须为有限正数")
    if size_bytes / MIB > max_mb:
        raise ValueError(f"模型包体积超过 {max_mb:g} MB，实际 {size_bytes / MIB:.6f} MB")


def _metadata(manifest):
    if manifest.get("schema") != SCHEMA:
        raise ValueError(f"schema 必须为 {SCHEMA}")
    for key in ("bundle_id", "model_family"):
        value = manifest.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} 必须为非空文本")
    factors = manifest.get("factor_list")
    if (not isinstance(factors, list) or any(not isinstance(factor, str) or not factor.strip() for factor in factors)
            or len(set(factors)) != len(factors)):
        raise ValueError("factor_list 须为有序且无重复的因子名列表")
    for key in ("universe_spec", "target_label_spec", "preprocessing_spec"):
        value = manifest.get(key)
        if not (isinstance(value, dict) or (isinstance(value, str) and value.strip())):
            raise ValueError(f"{key} 须为 JSON 对象或非空文本")


def _fold_day(value, fold_id, field):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{fold_id} 的 {field} 须为 ISO 日期 YYYY-MM-DD") from None
    if day.isoformat() != value:
        raise ValueError(f"{fold_id} 的 {field} 须为 ISO 日期 YYYY-MM-DD")
    return day


def _fold_files(folds, files):
    """解析折次及包中文件一一对应关系，先拒绝越界与不满足因果顺序的折。"""
    if not isinstance(folds, list) or not folds:
        raise ValueError("folds 须为非空列表")
    ids, names, selected = set(), set(), {}
    for fold in folds:
        if not isinstance(fold, dict) or any(key not in fold for key in _FOLD_FIELDS):
            raise ValueError(f"folds 每折必须包含 {', '.join(_FOLD_FIELDS)}")
        fold_id = fold["fold_id"]
        if not ((isinstance(fold_id, str) and fold_id.strip()) or (type(fold_id) is int and fold_id >= 0)):
            raise ValueError("fold_id 须为非负整数或非空文本")
        if str(fold_id) in ids:
            raise ValueError(f"fold_id 重复：{fold_id}")
        ids.add(str(fold_id))
        if type(fold["seed"]) is not int or not isinstance(fold["hyperparams"], dict):
            raise ValueError(f"{fold_id} 的 seed 须为整数，hyperparams 须为 JSON 对象")
        train_start, train_end, predict_start, predict_end = (
            _fold_day(fold[key], fold_id, key) for key in _FOLD_FIELDS[1:5]
        )
        if not train_start <= train_end < predict_start <= predict_end:
            raise ValueError(f"{fold_id} 不满足因果顺序 train_start <= train_end < predict_start <= predict_end")
        model_type = fold["model_type"]
        relpath = _portable_relpath(fold["artifact_relpath"])
        if (not isinstance(model_type, str) or model_type not in _EXTENSIONS
                or Path(relpath).suffix.casefold() not in _EXTENSIONS[model_type]
                or relpath.casefold() == MANIFEST_NAME):
            raise ValueError(f"{fold_id} 的参数扩展名与 model_type 不匹配：{relpath}")
        if relpath.casefold() in names:
            raise ValueError(f"多个折引用同一参数路径：{relpath}")
        names.add(relpath.casefold())
        if relpath not in files:
            raise ValueError(f"模型参数文件不存在：{relpath}")
        selected[relpath] = files[relpath]
    extras = files.keys() - selected.keys() - {MANIFEST_NAME}
    if extras:
        raise ValueError(f"模型包包含清单外文件：{', '.join(sorted(extras))}")
    return selected


def _file_sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _manifest_sha256(manifest):
    content = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    return sha256(_json_bytes(content, canonical=True)).hexdigest()


def _artifact_sizes(selected):
    sizes = {name: _plain_stat(path).st_size for name, path in selected.items()}
    if any(not size for size in sizes.values()):
        raise ValueError("模型折参数文件不能为空")
    return sizes


def write_model_manifest(model_dir, *, bundle_id, model_family, factor_list, universe_spec, target_label_spec,
                         preprocessing_spec, folds, max_mb=50.0) -> dict:
    """汇总已保存折。摘要采用去掉 manifest_sha256 后，键排序、紧凑的 UTF-8 JSON。"""
    directory = _plain_directory(model_dir)
    manifest = {
        "schema": SCHEMA, "bundle_id": bundle_id, "model_family": model_family,
        "factor_list": factor_list, "universe_spec": universe_spec, "target_label_spec": target_label_spec,
        "preprocessing_spec": preprocessing_spec, "folds": list(folds),
    }
    # 先转为标准 JSON 类型，确保写入前后清单哈希口径一致。
    manifest = json.loads(_json_bytes(manifest))
    _metadata(manifest)
    selected = _fold_files(manifest["folds"], _model_files(directory))
    sizes = _artifact_sizes(selected)
    total = sum(sizes.values())
    _check_budget(total, max_mb)
    for fold in manifest["folds"]:
        relpath = fold["artifact_relpath"]
        fold.update(sha256=_file_sha256(selected[relpath]), size_bytes=sizes[relpath])
    manifest.update(total_size_bytes=total, total_size_mb=total / MIB)
    manifest["manifest_sha256"] = _manifest_sha256(manifest)
    content = _json_bytes(manifest) + b"\n"
    _check_budget(total + len(content), max_mb)
    _write_atomic(directory / MANIFEST_NAME, lambda path: path.write_bytes(content), staging_dir=directory.parent)
    return manifest


def verify_model_bundle(model_dir, *, max_mb=50.0) -> dict:
    """核验因果日期、文件和 SHA256。容量上限包含清单本身，清单总量统计参数文件。"""
    directory = _plain_directory(model_dir)
    path = directory / MANIFEST_NAME
    info = _plain_stat(path)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"模型清单须为普通文件：{path}")
    _check_budget(info.st_size, max_mb)
    manifest = _read_json_object(path)
    _metadata(manifest)
    if manifest.get("manifest_sha256") != _manifest_sha256(manifest):
        raise ValueError("manifest_sha256 与模型清单内容不符")

    selected = _fold_files(manifest.get("folds"), _model_files(directory))
    sizes = _artifact_sizes(selected)
    total = sum(sizes.values())
    _check_budget(info.st_size + total, max_mb)
    if (type(manifest.get("total_size_bytes")) is not int or manifest["total_size_bytes"] != total
            or type(manifest.get("total_size_mb")) not in (int, float) or manifest["total_size_mb"] != total / MIB):
        raise ValueError("模型包 total_size_bytes 或 total_size_mb 与参数文件不符")
    for fold in manifest["folds"]:
        relpath = fold["artifact_relpath"]
        if type(fold.get("size_bytes")) is not int or fold["size_bytes"] != sizes[relpath]:
            raise ValueError(f"模型参数 size_bytes 不符：{relpath}")
        fingerprint = fold.get("sha256")
        if (not isinstance(fingerprint, str) or not re.fullmatch("[0-9a-f]{64}", fingerprint)
                or fingerprint != _file_sha256(selected[relpath])):
            raise ValueError(f"模型参数 SHA256 不符：{relpath}")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (("verify", "核验模型包"), ("inspect", "核验并打印模型清单")):
        subcommand = commands.add_parser(command, help=help_text)
        subcommand.add_argument("--model-dir", type=Path, required=True)
        subcommand.add_argument("--max-mb", type=float, default=50.0)
    args = parser.parse_args(argv)
    try:
        manifest = verify_model_bundle(args.model_dir, max_mb=args.max_mb)
    except (OSError, OverflowError, ValueError, TypeError) as exc:
        print(f"model_store: {exc}", file=sys.stderr)
        return 2
    if args.command == "inspect":
        print(_json_bytes(manifest).decode("utf-8"))
    else:
        print(f"{manifest['bundle_id']} {manifest['model_family']} "
              f"{len(manifest['folds'])} 折 / {manifest['total_size_mb']:.3f} MB，核验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
