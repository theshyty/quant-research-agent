"""只核查登记式。显式提供当期可用表达式时，按同位置节点匹配检查结构相似度。"""

import argparse
import ast
import json
from pathlib import Path
import re

from engine.formula.parser import FormulaParser, walk

WINDOWS = frozenset({1, 3, 5, 10, 20, 40, 60, 120})
ALIASES = {"ts_delay": "delay", "mean": "ts_mean", "stddev": "ts_std", "correlation": "ts_corr",
           "rank": "cs_rank", "sum": "ts_sum", "covariance": "ts_cov", "ts_delta": "delta"}
WINDOW_OPS = {"delay", "delta", "decay_linear", "ts_decay_linear", "ts_ema", "ts_mean", "ts_std",
              "ts_min", "ts_max", "ts_sum", "ts_cov", "ts_corr", "ts_rank", "ts_argmin", "ts_argmax",
              "ts_skew", "ts_kurt", "ts_count", "ts_zscore"}


def _dsl_tree(node):
    # DSL 允许布尔运算和幂。直接使用已校验的 Python AST，保留一元逻辑和负号的区别。
    if isinstance(node, ast.Name):
        return "field", node.id
    if isinstance(node, ast.Constant):
        return "value", node.value
    if isinstance(node, ast.Call):
        return "call", node.func.id, *map(_dsl_tree, node.args)
    if isinstance(node, ast.UnaryOp):
        return "unary", "not" if isinstance(node.op, ast.Not) else "-", _dsl_tree(node.operand)
    if isinstance(node, ast.BinOp):
        op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}[type(node.op)]
        return "binary", op, _dsl_tree(node.left), _dsl_tree(node.right)
    if isinstance(node, ast.Compare):
        parts = [node.left, *node.comparators]
        pairs = [("binary", {ast.Eq: "==", ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<="}[type(op)],
                  _dsl_tree(parts[i]), _dsl_tree(parts[i+1])) for i, op in enumerate(node.ops)]
        values, op = pairs, "&&"
    else:
        values, op = list(map(_dsl_tree, node.values)), "&&" if isinstance(node.op, ast.And) else "||"
    tree = values[0]
    for child in values[1:]:
        tree = "binary", op, tree, child
    return tree


def _tree(spec):
    text = spec["formula"].strip()
    if spec.get("backend") == "dsl":
        from engine.formula.dsl_parser import parse
        return _dsl_tree(parse(text))
    # 父因子编号常含连字符，先转为单一字段。带引号的分类参数按字面值处理。
    for name in sorted(spec.get("parents", []), key=len, reverse=True):
        text = text.replace(name, re.sub(r"\W", "_", name))
    text = re.sub(r"""(['"])(.*?)\1""", lambda m: "category_" + m[2].encode().hex(), text)
    return FormulaParser(text).parse()


def _budget(tree):
    if tree[0] in {"field", "value"}:
        return 0, 0
    children = [_budget(child) for child in tree[2:]]
    return 1 + max(d for d, _ in children), 1 + sum(n for _, n in children)


def _root(tree):
    kind, name = tree[:2]
    if kind == "value":
        return kind, "<number>"
    return kind, ALIASES.get(name, name) if kind == "call" else name


def _matches(left, right):
    if _root(left) != _root(right):
        return 0
    return 1 + sum(_matches(a, b) for a, b in zip(left[2:], right[2:]))


def inspect_formula(spec, peers=()):
    """输入为预先锁定的登记式。复杂度、窗口和结构相似度均不得由历史表现反推。"""
    tree = _tree(spec)
    depth, count = _budget(tree)
    if depth > 5 or count > 12:
        raise ValueError(f"超过 v9 登记式预算，实际深度 {depth}，算子节点 {count}")
    fixed, declared = spec.get("fixed_smoothing", []), spec.get("windows", [])
    if not all(isinstance(seq, list) and all(type(w) is int and w in WINDOWS for w in seq)
               for seq in (fixed, declared)):
        raise ValueError("窗口和固定平滑须为离散刻度列表")
    used = set()
    for node in walk(tree):
        kind, name = _root(node)
        if kind == "call" and name in WINDOW_OPS:
            window = node[-1]
            if window[0] != "value" or window[1] not in WINDOWS:
                raise ValueError(f"{name} 的窗口未采用 v9 冻结刻度")
            used.add(int(window[1]))
    if len(set(declared) | (used - set(fixed))) > 2:
        raise ValueError("可调窗口超过两个，固定平滑须在任务书中预登记")
    size = sum(1 for _ in walk(tree))
    similarity, closest, checked = None, None, 0
    for peer in peers:
        other = _tree(peer)
        if tree == other:
            raise ValueError(f"与 {peer['factor_id']} 公式完全重复，结构相似度 1.00")
        score = 2 * _matches(tree, other) / (size + sum(1 for _ in walk(other)))
        if similarity is None or score > similarity:
            similarity, closest = score, peer["factor_id"]
        checked += 1
    incremental = similarity is not None and similarity >= .80
    from .periods import information_profile
    return dict(**information_profile(spec), factor_id=spec["factor_id"], depth=depth, nodes=count, windows=sorted(used),
                requires_incremental_comparison=incremental, peer_count=checked, max_similarity=similarity, closest=closest,
                scope="登记式和指定对照" if checked else "仅登记式，结构去重待核")


def research_peers(rows, category, scope):
    """调用者提供研究时点快照。不取观察、休眠、不同类别或不同作用域的成员。"""
    from ...report.factor_usage import ACTIVE

    return [r for r in rows if r.get("lifecycle_status") == ACTIVE
            and r.get("factor_category") == category and r.get("value_scope") == scope
            and not r.get("_pool_blocked")]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--reference", type=Path, help="同期公式清单，JSON 对象内含 factors 数组")
    parser.add_argument("--active-only", action="store_true", help="从同期目录筛选同类别同范围的在役对照")
    parser.add_argument("--out", type=Path, help="新建结构检查 JSON；省略时打印")
    args = parser.parse_args(argv)
    spec = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    peers = json.loads(args.reference.read_text(encoding="utf-8-sig"))["factors"] if args.reference else []
    if args.active_only:
        if not args.reference or not spec.get("value_scope") or not spec.get("factor_category"):
            parser.error("--active-only 需要同期目录及候选类别和作用域")
        peers = research_peers(peers, spec["factor_category"], spec["value_scope"])
    if args.reference and not peers:
        parser.error("对照清单为空，不能据此确认结构去重")
    try:
        result = inspect_formula(spec, peers)
    except ValueError as exc:
        parser.error(str(exc))
    content = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with args.out.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content + "\n")
    else:
        print(content)


if __name__ == "__main__":
    main()
