"""python -m engine.strategies"""

import argparse
import json
import shutil
from pathlib import Path
import sys

from .registration.freeze import register, write_new
from .registration.records import read_json
from .workflow import compose_analytics, develop, review, screen, seal


def initialize(destination):
    """只取项目内的空模板。登记、授权、模拟和开封均须另行执行。"""
    source = Path(__file__).resolve().parents[2] / "examples" / "strategy_research"
    templates = sorted(x for x in source.iterdir() if x.suffix in (".csv", ".json"))
    if len(templates) != 13 or len({x.name for x in templates}) != len(templates):
        raise ValueError("流程模板缺失或存在重名")
    destination.mkdir(parents=True, exist_ok=False)
    for path in templates:
        shutil.copyfile(path, destination / path.name)
    return {"batch": str(destination.resolve()), "templates": [x.name for x in templates]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="日线策略 v9.3 本地复核。不会自动交易、开盲盒或改正式库。")
    sub = parser.add_subparsers(dest="stage", required=True)
    init = sub.add_parser("init", help="为新批次复制分阶段空模板")
    init.add_argument("--out", required=True, type=Path)
    demo = sub.add_parser("demo", help="在全新目录生成可检查的合成批次并复算")
    demo.add_argument("--out", required=True, type=Path)
    for stage, label in (("register", "登记初始卡和计划"), ("screen", "按纸面分层安排抽检"),
                         ("dev", "核对账户、试验与独立性"), ("seal", "封存开发证据"),
                         ("review", "复算已获准的样本外证据")):
        command = sub.add_parser(stage, help=label)
        command.add_argument("--batch", required=True, type=Path)
        if stage in ("screen", "dev", "review"):
            command.add_argument("--out", type=Path, help="另存新 JSON，已有文件不覆盖")
        if stage == "review":
            command.add_argument("--seal-sha256", required=True, help="封存时另存的指纹")
            command.add_argument("--forward-end", help="已到的事前复核日，默认只复核原始窗口")
            command.add_argument("--queue", type=Path, help="可选，另存完整待审证据的个人目录")
            command.add_argument("--account-analysis", type=Path, help="可选。合并本批账户核验与独立压力诊断")
    args = parser.parse_args(argv)
    try:
        if args.stage == "init":
            result = initialize(args.out)
        elif args.stage == "demo":
            from .demo import run_demo

            result = run_demo(args.out)
        elif args.stage == "review":
            result = review(args.batch, args.seal_sha256, forward_end=args.forward_end)
            if args.account_analysis:
                result = compose_analytics(read_json(args.account_analysis), result)
            if args.queue:
                from ..review_queue import queue_review
                source = args.batch / "research_card.json"
                result["review_file"] = str(queue_review("strategy", result, source, args.queue))
        else:
            result = {"register": register, "screen": screen, "dev": develop, "seal": seal}[args.stage](args.batch)
        if args.stage in ("screen", "dev", "review") and args.out:
            write_new(args.out, result)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, IndexError, OverflowError) as exc:
        print(f"{args.stage} 无法完成。{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
