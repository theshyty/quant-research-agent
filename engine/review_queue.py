"""人工复核候选单。仅归档证据，不追加在役成员或覆盖既有裁决。"""

from hashlib import sha256
import json
from pathlib import Path




def queue_review(kind: str, result: dict, source: Path, directory: Path) -> Path:
    """将本次复算生成的待审材料按内容摘要归档，拒绝错误状态或材料冲突。"""
    if kind == "factor":
        if (
            result["review"]["status"] not in ("pending_user_review", "full_pass")
            or (result.get("decision") or {}).get("decision") == "reject"
        ):
            raise ValueError("因子不满足人工送审条件")
        name = result["factor_id"]
    elif kind == "strategy":
        if result["user_review"]["status"] != "pending_user_review":
            raise ValueError("策略仅观察，未进入待审范围")
        name = result["admission_review"]["selected"]
    else:
        raise ValueError("复核类型须为 factor 或 strategy")
    record = dict(
        kind=kind,
        candidate=name,
        status="pending_user_review",
        can_deploy=False,
        source=source.resolve(strict=True).name,
        evidence=result,
    )
    content = json.dumps(record, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False).encode()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (sha256(content).hexdigest() + ".json")
    if target.exists() and target.read_bytes() == content:
        return target
    with target.open("xb") as f:
        f.write(content)
    return target
