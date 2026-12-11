from collections import OrderedDict
import math
import operator
import re
import torch


TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d*)?(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)|([a-z_]\w*)|(>=|<=|==|!=|&&|\|\||[-+*/^?:,()<>|&=]))", re.I)


LEVEL = {
    "or": 10, "||": 10, "|": 10, "and": 20, "&&": 20, "&": 20,
    "<": 30, ">": 30, "<=": 30, ">=": 30, "==": 30, "=": 30, "!=": 30,
    "+": 40, "-": 40, "*": 50, "/": 50, "^": 70,
}


BINARY = {
    "+": operator.add, "-": operator.sub, "*": operator.mul,
    "/": operator.truediv, "^": operator.pow, "<": operator.lt, ">": operator.gt,
    "<=": operator.le, ">=": operator.ge, "==": operator.eq, "=": operator.eq, "!=": operator.ne,
}


DEPENDENT = {"open", "high", "low", "close", "volume", "qvolume", "vwap", "cap",
             "ret", "returns", "sector", "industry", "subindustry", "index_open", "index_close",
             "dtmp", "dtm", "dbm", "hd", "ld", "tr", "l", "compound19", "sequence"}


class FormulaParser:
    def __init__(self, source):
        source = source.strip().lower()
        self.tokens = []
        position = 0
        while position < len(source):
            match = TOKEN.match(source, position)
            if not match:
                raise ValueError(f"Invalid token at {source[position:position + 30]!r}")
            number, name, punctuation = match.groups()
            self.tokens.append(float(number) if number is not None else (name or punctuation))
            position = match.end()
        self.tokens.append(None)
        self.position = 0

    def peek(self):
        return self.tokens[self.position]

    def take(self, expected=None):
        value = self.peek()
        if expected is not None and value != expected:
            raise ValueError(f"Expected {expected!r}, got {value!r}")
        if value is None:
            raise ValueError("Unexpected end of expression")
        self.position += 1
        return value

    def expression(self, minimum=0):
        first = self.take()
        if isinstance(first, float):
            result = ("value", first)
        elif first in ("+", "-"):
            result = ("unary", first, self.expression(60))
        elif first == "(":
            result = self.expression()
            self.take(")")
        elif re.fullmatch(r"[a-z_]\w*", first):
            if self.peek() == "(":
                self.take("(")
                arguments = [self.expression()]
                while self.peek() == ",":
                    self.take(",")
                    arguments.append(self.expression())
                self.take(")")
                result = ("call", first, *arguments)
            else:
                result = ("field", first)
        else:
            raise ValueError(f"Unexpected token: {first!r}")
        while True:
            next_token = self.peek()
            if next_token == "?" and minimum <= 5:
                self.take("?")
                positive = self.expression()
                self.take(":")
                result = ("call", "where", result, positive, self.expression(5))
                continue
            level = LEVEL.get(next_token, -1)
            if level < minimum:
                return result
            name = self.take()
            result = ("binary", name, result, self.expression(level if name == "^" else level + 1))

    def parse(self):
        tree = self.expression()
        if self.peek() is not None:
            raise ValueError(f"Unexpected trailing token: {self.peek()!r}")
        return tree


def walk(tree):
    yield tree
    for child in tree[2:]:
        if isinstance(child, tuple):
            yield from walk(child)


def clean(x):
    return torch.where(torch.isfinite(x), x, torch.nan)


def zero_invalid(x):
    return torch.where(torch.isfinite(x), x, 0.0)


def percentile_rank(values, *, dtype=torch.float32):
    """Average ties exactly, preserving the input's missing mask."""
    ordered, indices = values.sort(dim=-1)
    finite = torch.isfinite(ordered)
    size = values.shape[-1]
    positions = torch.arange(size, device=values.device, dtype=torch.int32)
    different = (ordered[..., 1:] != ordered[..., :-1]) | ~finite[..., 1:]
    edge = torch.ones_like(finite[..., :1])
    left = torch.where(torch.cat((edge, different), dim=-1), positions, 0).cummax(dim=-1).values
    ends = torch.where(torch.cat((different, edge), dim=-1), positions, size - 1)
    right = ends.flip((-1,)).cummin(dim=-1).values.flip((-1,))
    average = ((left + right).to(dtype=dtype) * 0.5 + 1) / finite.sum(dim=-1, keepdim=True).clamp_min(1)
    average = torch.where(finite, average, torch.nan)
    return torch.empty_like(average).scatter_(-1, indices, average)


def demean_group(values, group, count):
    known = torch.isfinite(values) & (group >= 0)
    indices = group.clamp_min(0)
    zero = values.new_zeros((values.shape[0], count))
    sums = zero.scatter_add(1, indices, torch.where(known, values, 0.0))
    counts = zero.scatter_add(1, indices, known.to(values.dtype))
    return torch.where(known, values - (sums / counts.clamp_min(1)).gather(1, indices), torch.nan)


def lag(x, window=1):
    count = int(window)
    if count < 0:
        raise ValueError("Negative lag")
    if count == 0:
        return x
    return torch.nn.functional.pad(x[:-count], (0, 0, min(count, len(x)), 0), value=torch.nan)


def _roll_sum(x, window):
    values = torch.nn.functional.pad(x.cumsum(0), (0, 0, 1, 0))
    first = torch.arange(1, len(x) + 1, device=x.device).sub(window).clamp_min(0)
    return values[1:] - values[first]


def _roll(x, window):
    valid = torch.isfinite(x)
    return _roll_sum(torch.where(valid, x, 0.0), window), _roll_sum(valid.to(x.dtype), window)


def _minimum(count, minimum):
    return (count >= minimum) & (count > 0)


def rolling_moment(x, window, minimum, kind):
    total, count = _roll(x, window)
    if kind in {"sum", "mean"}:
        value = total if kind == "sum" else total / count
    else:
        squares = _roll_sum(zero_invalid(x).square(), window)
        value = ((squares - total.square() / count) / (count - 1)).clamp_min(0).sqrt()
    return torch.where(_minimum(count, minimum), clean(value), torch.nan)


def pair_moment(x, y, window, minimum, kind):
    valid = torch.isfinite(x) & torch.isfinite(y)
    x, y = torch.where(valid, x, 0.0), torch.where(valid, y, 0.0)
    count = _roll_sum(valid.to(x.dtype), window)
    sx, sy = _roll_sum(x, window), _roll_sum(y, window)
    covariance = _roll_sum(x * y, window) - sx * sy / count
    if kind == "cov":
        value = covariance / (count - 1)
    else:
        syy = _roll_sum(y.square(), window)
        vary = (syy - sy.square() / count).clamp_min(0)
        stable_y = vary > 1e-12 * syy
        if kind == "beta":
            value = torch.where(stable_y, covariance / vary, torch.nan)
        else:
            sxx = _roll_sum(x.square(), window)
            varx = (sxx - sx.square() / count).clamp_min(0)
            value = torch.where(stable_y & (varx > 1e-12 * sxx),
                                (covariance / (varx * vary).sqrt()).clamp(-1, 1), torch.nan)
    return torch.where(_minimum(count, max(2, minimum)), clean(value), torch.nan)


def rolling_window(x, d, minimum, kind, extra=None, *, qlib=False):
    """Use a view over trailing sessions and limit the size of temporary CUDA tensors."""
    windows = torch.nn.functional.pad(x, (0, 0, d - 1, 0), value=torch.nan).unfold(0, d, 1)
    block = max(1, min(80, 6_000_000 // (d * x.shape[1])))
    device, dtype = x.device, x.dtype
    index = torch.arange(d, device=device, dtype=dtype)
    if kind == "decay":
        weights = index + 1
    elif kind == "wma":
        weights = 0.9 ** (d - 1 - index)
    chunks = []
    for start in range(0, len(x), block):
        view = windows[start:start + block]
        valid = torch.isfinite(view)
        count = valid.sum(dim=-1)
        enough = _minimum(count, minimum)
        if kind in {"max", "min", "argmax", "argmin", "highday", "lowday"}:
            maximum = kind in {"max", "argmax", "highday"}
            fill = -torch.inf if maximum else torch.inf
            ordered = torch.where(valid, view, fill)
            result, locations = (ordered.max(-1) if maximum else ordered.min(-1))
            if kind in {"highday", "lowday"}:
                result = (d - 1 - locations).to(dtype=dtype)
            if kind in {"argmax", "argmin"}:
                result = (locations + 1).to(dtype=dtype)
                if qlib and start < d - 1:
                    padding = (d - 1 - torch.arange(start, start + len(view), device=device)).clamp_min(0)
                    result = result - padding[:, None]
        elif kind == "rank":
            last = view[..., -1:]
            eq = ((view == last) & valid).sum(-1)
            lt = ((view < last) & valid).sum(-1)
            result = (lt + (eq + 1) * 0.5).to(dtype=dtype) / count.clamp_min(1)
            enough &= torch.isfinite(last[..., 0])
        elif kind in {"decay", "wma", "prod"}:
            if kind == "prod":
                result = torch.where(valid, view, 1.0).prod(-1)
            else:
                result = (torch.where(valid, view, 0.0) * weights).sum(-1) / (valid * weights).sum(-1)
        elif kind == "quantile":
            ordered = torch.where(valid, view, torch.inf).sort(-1).values
            point = (count - 1).clamp_min(0).to(dtype=dtype) * extra
            lo = point.floor().long().unsqueeze(-1)
            hi = point.ceil().long().unsqueeze(-1)
            a, b = ordered.gather(-1, lo)[..., 0], ordered.gather(-1, hi)[..., 0]
            result = torch.lerp(a, b, (point - point.floor()).to(dtype=dtype))
        elif kind in {"slope", "rsquare", "resi"}:
            vx = torch.where(valid, index, 0.0)
            vy = torch.where(valid, view, 0.0)
            x0 = vx.sum(-1) / count
            y0 = vy.sum(-1) / count
            dx = torch.where(valid, index - x0[..., None], 0.0)
            dy = torch.where(valid, view - y0[..., None], 0.0)
            xx = dx.square().sum(-1)
            xy = (dx * dy).sum(-1)
            beta = xy / xx
            if kind == "slope":
                result = beta
            elif kind == "rsquare":
                yy = dy.square().sum(-1)
                result = torch.where((yy / (count - 1)).sqrt() > 2e-5, xy.square() / (xx * yy), torch.nan)
            else:
                result = view[..., -1] - (y0 + beta * (d - 1 - x0))
        else:
            raise ValueError(f"Unknown CUDA rolling operation: {kind}")
        chunks.append(torch.where(enough, clean(result), torch.nan))
    return torch.cat(chunks, dim=0)


def _sma(x, n, weight):
    if not 0 < weight <= n:
        raise ValueError("Invalid SMA smoothing weight")
    alpha = weight / n
    values = torch.full_like(x, torch.nan)
    state = torch.full_like(x[0], torch.nan)
    for day, value in enumerate(x):
        valid = torch.isfinite(value)
        update = torch.where(torch.isfinite(state), state.lerp(value, alpha), value)
        state = torch.where(valid, update, state)
        values[day] = torch.where(valid, state, torch.nan)
    return values


class FormulaEngine:
    def __init__(self, fields, source):
        self.fields = fields
        self.source = source
        self.template = fields["close"]
        self.qlib = source.startswith("QLIB")
        self.cache = OrderedDict()
        self.shared = {}

    def scalar(self, value):
        return value if isinstance(value, torch.Tensor) else self.template.new_tensor(value)

    def array(self, name):
        if name in self.fields:
            return self.fields[name]
        if name in self.shared:
            return self.shared[name]
        opened, close, high, low = (self.fields[k] for k in ("open", "close", "high", "low"))
        if name in {"ret", "returns"}:
            value = (close / lag(close)) - 1
        elif name.startswith("adv") and name[3:].isdigit():
            window = int(name[3:])
            value = rolling_moment(self.fields["amount"], window, window, "mean")
        elif name in {"dm", "dtm", "dbm"}:
            previous = lag(opened)
            if name == "dbm":
                value = self.choose(self.compare(">=", opened, previous), 0,
                                    torch.maximum(opened - low, opened - previous))
            else:
                value = self.choose(self.compare("<=", opened, previous), 0,
                                    torch.maximum(high - opened, opened - previous))
        elif name == "hd":
            value = high - lag(high)
        elif name == "ld":
            value = lag(low) - low
        elif name == "tr":
            previous = lag(close)
            value = torch.maximum(high - low, torch.maximum((high - previous).abs(), (low - previous).abs()))
        elif name == "compound19":
            value = (close / lag(close, 19)).pow(1 / 20) - 1
        elif name == "l":
            value = low
        elif name == "sequence":
            return -1.0
        else:
            raise KeyError(f"Unknown formula input {name!r}")
        self.shared[name] = clean(value)
        return self.shared[name]

    def compare(self, name, left, right):
        left, right = self.scalar(left), self.scalar(right)
        known = torch.isfinite(left) & torch.isfinite(right)
        return torch.where(known, BINARY[name](left, right).to(self.template.dtype), torch.nan)

    def choose(self, condition, left, right):
        condition = self.scalar(condition)
        return torch.where(torch.isfinite(condition), torch.where(condition != 0, self.scalar(left), self.scalar(right)),
                           torch.nan)

    def _binary(self, name, left, right):
        if name in ("and", "&&", "&", "or", "||", "|"):
            left, right = self.scalar(left), self.scalar(right)
            valid_left, valid_right = torch.isfinite(left), torch.isfinite(right)
            if name in ("and", "&&", "&"):
                yes = (left != 0) & (right != 0) & valid_left & valid_right
                no = ((left == 0) & valid_left) | ((right == 0) & valid_right)
            else:
                yes = ((left != 0) & valid_left) | ((right != 0) & valid_right)
                no = (left == 0) & (right == 0) & valid_left & valid_right
            return torch.where(yes, 1.0, torch.where(no, 0.0, torch.nan)).to(self.template.dtype)
        if name in {"<", ">", "<=", ">=", "==", "=", "!="}:
            return self.compare(name, left, right)
        if all(isinstance(x, float) for x in (left, right)):
            # Constant parts are deliberately folded without creating a full stock-day matrix.
            return BINARY[name](left, right)
        return clean(BINARY[name](self.scalar(left), self.scalar(right)))

    def call(self, name, args, filtered):
        x = args[0]
        if name in {"abs", "log", "sign"}:
            return clean({"abs": torch.abs, "log": torch.log, "sign": torch.sign}[name](self.scalar(x)))
        if name == "where":
            return self.choose(*args)
        if name == "filter":
            return self.choose(args[1], x, math.nan)
        if name == "sequence":
            return int(x)
        if name in {"delay", "delta"}:
            back = lag(x, args[1] if len(args) > 1 else 1)
            return back if name == "delay" else x - back
        if name == "rank":
            return percentile_rank(x, dtype=x.dtype)
        if name == "scale":
            k = 1.0 if len(args) == 1 else args[1]
            return clean(x * k / zero_invalid(x).abs().sum(dim=1, keepdim=True))
        if name == "indneutralize":
            group = args[1]
            return demean_group(x, group, 1 + self.fields["group_count"])
        if name == "signedpower":
            return clean(torch.sign(x) * torch.pow(torch.abs(x), args[1]))
        if name in {"max", "min", "greater", "less"}:
            y = args[1]
            if name in {"max", "min"} and isinstance(y, float) and y >= 1:
                return rolling_window(x, int(y), int(y), name)
            op = torch.maximum if name in {"max", "greater"} else torch.minimum
            return op(self.scalar(x), self.scalar(y))
        if name == "sma":
            return _sma(x, *args[1:])
        if name in {"corr", "correlation", "covariance", "coviance"}:
            d = int(args[2])
            return pair_moment(x, args[1], d, 2 if self.qlib else d,
                               "corr" if name.startswith("corr") else "cov")
        if name == "regbeta":
            if not isinstance(args[1], torch.Tensor):
                d = int(args[-1])
                return rolling_window(x, d, d, "slope")
            d = int(args[2])
            return pair_moment(x, args[1], d, 20 if filtered else d, "beta")
        if name == "sumif":
            selected = self.choose(args[2], x, 0)
            return rolling_moment(selected, int(args[1]), int(args[1]), "sum")
        if len(args) < 2 or not isinstance(args[1], (float, int)):
            raise ValueError(f"Invalid arguments for {name}: {len(args)}")
        d = int(args[1])
        if d < 1 or d > 252:
            raise ValueError(f"Unsupported rolling window for {name}: {d}")
        window = {
            "sum": "sum", "count": "sum", "mean": "mean", "ma": "mean",
            "std": "std", "stddev": "std", "tsmin": "min", "ts_min": "min",
            "tsmax": "max", "ts_max": "max", "tsrank": "rank", "ts_rank": "rank",
            "ts_argmax": "argmax", "idxmax": "argmax",
            "ts_argmin": "argmin", "idxmin": "argmin",
            "highday": "highday", "lowday": "lowday", "decaylinear": "decay", "decay_linear": "decay",
            "wma": "wma", "product": "prod", "prod": "prod",
            "quantile": "quantile", "slope": "slope", "rsquare": "rsquare", "resi": "resi",
        }[name]
        minimum = 1 if self.qlib else d
        if window in {"sum", "mean", "std"}:
            return rolling_moment(x, d, minimum, window)
        return rolling_window(x, d, minimum, window, args[2] if len(args) > 2 else None, qlib=self.qlib)

    def evaluate(self, tree):
        if tree in self.cache:
            self.cache.move_to_end(tree)
            return self.cache[tree]
        kind, name, *arguments = tree
        if kind == "value":
            return name
        if kind == "field":
            return self.array(name)
        if kind == "unary":
            value = self.evaluate(arguments[0])
            return -value if name == "-" else value
        values = [self.evaluate(child) for child in arguments]
        if kind == "binary":
            value = self._binary(name, *values)
        else:
            value = self.call(name, values, any(child[:2] == ("call", "filter") for child in arguments))
        self.cache[tree] = value
        if len(self.cache) > 10:
            self.cache.popitem(last=False)
        return value

    def score(self, formula):
        tree = FormulaParser(formula).parse()
        result = self.evaluate(tree)
        return torch.broadcast_to(clean(self.scalar(result)), self.template.shape)
