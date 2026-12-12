import re
from engine.formula.parser import FormulaParser


def formula_tree(row):
    formula = row["formula"]
    for parent in row.get("parents", []):
        formula = formula.replace(parent, re.sub(r"[^\w]", "_", parent))
    return FormulaParser(formula).parse()


def operator_budget(tree):
    if tree[0] in {"value", "field"}:
        return 0, 0
    children = [operator_budget(child) for child in tree[2:]]
    return 1 + max(depth for depth, _ in children), 1 + sum(nodes for _, nodes in children)


def normalized_root(tree):
    kind, name = tree[:2]
    aliases = {"ts_delay": "delay", "mean": "ts_mean", "stddev": "ts_std", "correlation": "ts_corr",
               "rank": "cs_rank", "sum": "ts_sum", "covariance": "ts_cov"}
    return kind, "<number>" if kind == "value" else aliases.get(name, name) if kind == "call" else name


def matched_nodes(left, right):
    if normalized_root(left) != normalized_root(right):
        return 0
    return 1 + sum(matched_nodes(a, b) for a, b in zip(left[2:], right[2:]))
