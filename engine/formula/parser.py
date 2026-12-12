"""Syntax-only extraction of the original formula parser; no numerical runtime."""

import re

TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d*)?(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)|([a-z_]\w*)|(>=|<=|==|!=|&&|\|\||[-+*/^?:,()<>|&=]))", re.I)

LEVEL = {
    "or": 10, "||": 10, "|": 10, "and": 20, "&&": 20, "&": 20,
    "<": 30, ">": 30, "<=": 30, ">=": 30, "==": 30, "=": 30, "!=": 30,
    "+": 40, "-": 40, "*": 50, "/": 50, "^": 70,
}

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
