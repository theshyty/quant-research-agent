"""Run independent factor stages from the repository root."""

import argparse
import importlib
import json
from pathlib import Path
import sys


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    stages = {"structure": "signals.structure", "screen": "screening.scores", "audit": "screening.audit",
              "prepare": "validation.prepare", "registry": "validation.registry",
              "admission": "evaluation.admission", "diagnose": "evaluation.diagnostics"}
    try:
        if arguments and arguments[0] in stages:
            module = importlib.import_module("engine.factors." + stages[arguments[0]])
            return module.main(arguments[1:]) or 0
        parser = argparse.ArgumentParser(description="因子独立工作流；阶段：" + ", ".join(stages))
        actions = parser.add_subparsers(dest="action", required=True)
        for name in ("init", "demo"):
            actions.add_parser(name).add_argument("--out", type=Path, required=True)
        args = parser.parse_args(arguments)
        from .workflow import initialize, demo
        result = (initialize if args.action == "init" else demo)(args.out)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"factors: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
