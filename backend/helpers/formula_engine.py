"""A small, safe salary-formula evaluator.

Formulas reference other template columns BY NAME using [Column Name] tokens (single-word
headers may also be written bare, e.g. Basic). Supported:
  - arithmetic:  + - * /  parentheses, unary minus, postfix %  (e.g. [Basic] * 10%)
  - comparisons (inside IF): >  <  >=  <=  =  <>
  - functions:  SUM, MIN, MAX, ABS, ROUND, ROUNDUP, ROUNDDOWN, IF, AND, OR, NOT

It does NOT use eval(); a tiny tokenizer + recursive-descent parser builds an AST that is
evaluated against a `resolve(name)->number` callback supplied by the caller. ROUND uses the
mathematical rule (round half up).
"""
import re
import math
from decimal import Decimal, ROUND_HALF_UP, ROUND_UP, ROUND_DOWN, InvalidOperation


class FormulaError(Exception):
    pass


_TOKEN_RE = re.compile(
    r"""\s*(?:
        (?P<num>\d+\.\d+|\.\d+|\d+)
      | (?P<col>\[[^\]]*\])
      | (?P<op><=|>=|<>|[-+*/(),%<>=])
      | (?P<ident>[A-Za-z_][A-Za-z0-9_.]*)
    )""",
    re.VERBOSE,
)

_FUNCS = {"SUM", "ROUND", "ROUNDUP", "ROUNDDOWN", "MIN", "MAX", "ABS", "IF", "AND", "OR", "NOT"}
_CMP = {"<", ">", "<=", ">=", "=", "<>"}


def _tokenize(s: str):
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        m = _TOKEN_RE.match(s, i)
        if not m or m.end() == i:
            if s[i].isspace():
                i += 1
                continue
            raise FormulaError(f"Unexpected character '{s[i]}'")
        i = m.end()
        grp = m.lastgroup
        if grp is None:
            continue
        val = m.group(grp)
        if grp == "num":
            tokens.append(("num", float(val)))
        elif grp == "col":
            tokens.append(("col", val[1:-1].strip()))
        elif grp == "op":
            tokens.append(("op", val))
        elif grp == "ident":
            up = val.upper()
            if up in _FUNCS:
                tokens.append(("func", up))
            else:
                tokens.append(("col", val.strip()))
    return tokens


class _Parser:
    def __init__(self, tokens):
        self.t = tokens
        self.i = 0

    def _peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def _next(self):
        tok = self._peek()
        self.i += 1
        return tok

    def _expect(self, op):
        k, v = self._next()
        if k != "op" or v != op:
            raise FormulaError(f"Expected '{op}'")

    def parse(self):
        node = self._cmp()
        if self.i != len(self.t):
            raise FormulaError("Unexpected extra input in formula")
        return node

    def _cmp(self):
        left = self._add()
        k, v = self._peek()
        if k == "op" and v in _CMP:
            self._next()
            return ("cmp", v, left, self._add())
        return left

    def _add(self):
        node = self._mul()
        while True:
            k, v = self._peek()
            if k == "op" and v in ("+", "-"):
                self._next()
                node = ("bin", v, node, self._mul())
            else:
                return node

    def _mul(self):
        node = self._unary()
        while True:
            k, v = self._peek()
            if k == "op" and v in ("*", "/"):
                self._next()
                node = ("bin", v, node, self._unary())
            else:
                return node

    def _unary(self):
        k, v = self._peek()
        if k == "op" and v in ("+", "-"):
            self._next()
            inner = self._unary()
            return ("neg", inner) if v == "-" else inner
        return self._postfix()

    def _postfix(self):
        node = self._primary()
        while True:
            k, v = self._peek()
            if k == "op" and v == "%":
                self._next()
                node = ("pct", node)
            else:
                return node

    def _primary(self):
        k, v = self._next()
        if k == "num":
            return ("num", v)
        if k == "col":
            return ("col", v)
        if k == "func":
            self._expect("(")
            args = []
            if self._peek() != ("op", ")"):
                args.append(self._cmp())
                while self._peek() == ("op", ","):
                    self._next()
                    args.append(self._cmp())
            self._expect(")")
            return ("func", v, args)
        if k == "op" and v == "(":
            node = self._cmp()
            self._expect(")")
            return node
        raise FormulaError("Unexpected end of formula" if k is None else f"Unexpected '{v}'")


def _as_num(x):
    if isinstance(x, bool):
        return 1.0 if x else 0.0
    if isinstance(x, (int, float)):
        return float(x)
    raise FormulaError("Expected a number")


def _truthy(x):
    if isinstance(x, bool):
        return x
    return _as_num(x) != 0


def _quantize(x, n, rounding):
    try:
        return float(Decimal(str(float(x))).quantize(Decimal(1).scaleb(-int(n)), rounding=rounding))
    except (InvalidOperation, ValueError):
        raise FormulaError("Bad number for rounding")


def _eval(node, resolve):
    t = node[0]
    if t == "num":
        return node[1]
    if t == "col":
        return _as_num(resolve(node[1]))
    if t == "neg":
        return -_as_num(_eval(node[1], resolve))
    if t == "pct":
        return _as_num(_eval(node[1], resolve)) / 100.0
    if t == "bin":
        op = node[1]
        a = _as_num(_eval(node[2], resolve))
        b = _as_num(_eval(node[3], resolve))
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            if b == 0:
                raise FormulaError("Division by zero")
            return a / b
    if t == "cmp":
        op = node[1]
        a = _as_num(_eval(node[2], resolve))
        b = _as_num(_eval(node[3], resolve))
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b,
                "=": a == b, "<>": a != b}[op]
    if t == "func":
        name, args = node[1], node[2]
        if name == "IF":
            if len(args) < 2:
                raise FormulaError("IF needs a condition and a value")
            if _truthy(_eval(args[0], resolve)):
                return _eval(args[1], resolve)
            return _eval(args[2], resolve) if len(args) > 2 else 0.0
        if name == "AND":
            return all(_truthy(_eval(a, resolve)) for a in args)
        if name == "OR":
            return any(_truthy(_eval(a, resolve)) for a in args)
        if name == "NOT":
            return not _truthy(_eval(args[0], resolve)) if args else True
        vals = [_as_num(_eval(a, resolve)) for a in args]
        if name == "SUM":
            return math.fsum(vals)
        if name == "MIN":
            return min(vals) if vals else 0.0
        if name == "MAX":
            return max(vals) if vals else 0.0
        if name == "ABS":
            return abs(vals[0]) if vals else 0.0
        if name == "ROUND":
            return _quantize(vals[0], vals[1] if len(vals) > 1 else 0, ROUND_HALF_UP)
        if name == "ROUNDUP":
            return _quantize(vals[0], vals[1] if len(vals) > 1 else 0, ROUND_UP)
        if name == "ROUNDDOWN":
            return _quantize(vals[0], vals[1] if len(vals) > 1 else 0, ROUND_DOWN)
    raise FormulaError("Could not evaluate formula")


def evaluate(expr, resolve):
    """Evaluate a formula string. `resolve(column_name)` must return that column's numeric value.
    Raises FormulaError on any problem (unknown column, bad syntax, divide-by-zero)."""
    expr = (expr or "").strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    if not expr:
        return 0.0
    node = _Parser(_tokenize(expr)).parse()
    return _eval(node, resolve)


def extract_refs(expr):
    """Parse a formula (syntax-checking it) and return the set of column names it references.
    Raises FormulaError on a syntax error. Does NOT evaluate, so it is safe for validation."""
    expr = (expr or "").strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    if not expr:
        return set()
    node = _Parser(_tokenize(expr)).parse()
    refs = set()

    def walk(n):
        k = n[0]
        if k == "col":
            refs.add(n[1])
        elif k in ("neg", "pct"):
            walk(n[1])
        elif k in ("bin", "cmp"):
            walk(n[2])
            walk(n[3])
        elif k == "func":
            for a in n[2]:
                walk(a)

    walk(node)
    return refs
