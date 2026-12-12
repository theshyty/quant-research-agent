"""Original safe DSL syntax check; numerical execution remains separate."""
import ast
import math

FIELDS = set("open high low close adj_open adj_high adj_low adj_close volume total_turnover avg_price turnover_rate total_shares market_cap circulation_market_cap circulation_a prev_close limit_up limit_down industry eligible tier traded amplitude close_vwap_return open_close_return excess_return_equal_weight turnover_ratio_1d".split())

EVENTS = {
    "is_limit_up": "close >= limit_up - 0.005",
    "is_limit_down": "close <= limit_down + 0.005",
    "hit_limit_up": "high >= limit_up - 0.005",
    "broke_limit": "hit_limit_up and not is_limit_up",
}

ARITY = {name: 2 for name in ("ts_delay", "ts_delta", "ts_mean", "ts_std", "ts_sum", "ts_max", "ts_min", "ts_argmax", "ts_argmin", "ts_rank", "ts_skew", "ts_kurt", "decay_linear", "ts_zscore", "ts_count", "group_rank", "group_demean", "pow", "max", "min")}

ARITY.update({name: 1 for name in ("cs_rank", "cs_zscore", "tier_rank", "abs", "log", "sign", "sqrt")})

ARITY.update({name: 3 for name in ("ts_corr", "ts_cov", "clip", "where")})

class FormulaError(ValueError):
    """带机器可读原因的公式拒绝。"""
    def __init__(self, reason, detail):
        self.reason = reason
        super().__init__(f"{reason}: {detail}")

def parse(formula: str):
    """检查最多30个语义节点、深度8；不执行任意Python。"""
    if not isinstance(formula, str):
        raise FormulaError("PARSE_ERROR", "公式须为字符串")
    try:
        tree = ast.parse(formula.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise FormulaError("PARSE_ERROR", str(exc)) from exc
    count = 0

    def check(node, depth=1):
        nonlocal count
        count += 1
        if count > 30 or depth > 8:
            raise FormulaError("TOO_COMPLEX", "超过30个节点或8层")
        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, float, bool) or not math.isfinite(node.value):
                raise FormulaError("INVALID_CONSTANT", "仅允许有限数值和布尔常量")
            if type(node.value) is float and node.value.is_integer():
                node.value = int(node.value)
        elif isinstance(node, ast.Name):
            if node.id not in FIELDS and node.id not in EVENTS:
                raise FormulaError("UNKNOWN_FIELD", node.id)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            node.operand = check(node.operand, depth + 1)
            if isinstance(node.op, ast.UAdd):
                return node.operand
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            node.left, node.right = check(node.left, depth + 1), check(node.right, depth + 1)
            if isinstance(node.op, ast.Pow):
                return ast.Call(func=ast.Name(id="pow", ctx=ast.Load()), args=[node.left, node.right], keywords=[])
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            node.values = [check(x, depth + 1) for x in node.values]
        elif isinstance(node, ast.Compare) and all(isinstance(op, (ast.Gt, ast.Lt, ast.GtE, ast.LtE, ast.Eq)) for op in node.ops):
            node.left = check(node.left, depth + 1)
            node.comparators = [check(x, depth + 1) for x in node.comparators]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            if name not in ARITY or node.keywords or len(node.args) != ARITY[name]:
                raise FormulaError("UNKNOWN_OP", name)
            node.args = [check(x, depth + 1) for x in node.args]
            if name.startswith("ts_") or name == "decay_linear":
                window = node.args[-1]
                if not isinstance(window, ast.Constant) or type(window.value) is not int or not 1 <= window.value <= 250:
                    raise FormulaError("INVALID_WINDOW", "窗口须为1至250的整数常量")
        else:
            raise FormulaError("UNKNOWN_OP", type(node).__name__)
        return node

    return ast.fix_missing_locations(check(tree))
