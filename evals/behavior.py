"""Interpret the stock exercise as data. Never execute a submitted program."""

import ast
from itertools import product
import json
import operator


COMPARISONS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne,
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def digit(value):
    return type(value) is int and 0 <= value <= 9


def evaluate(node, inputs):
    if isinstance(node, ast.Name) and node.id in inputs:
        return inputs[node.id]
    if isinstance(node, ast.Constant) and digit(node.value):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not evaluate(node.operand, inputs)
    # Inspect every operand, even those skipped by short-circuit evaluation.
    if isinstance(node, ast.BoolOp):
        values = [evaluate(child, inputs) for child in node.values]
        if all(type(value) is bool for value in values):
            return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare) and all(type(op) in COMPARISONS for op in node.ops):
        values = [evaluate(child, inputs) for child in [node.left, *node.comparators]]
        return all(COMPARISONS[type(op)](a, b) for op, a, b in zip(node.ops, values, values[1:]))
    raise ValueError("unsupported gate expression")


def gate(expression, stock, units):
    if not digit(stock) or not digit(units) or not isinstance(expression, str) or len(expression) > 1024:
        raise ValueError("invalid gate input")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, RecursionError) as error:
        raise ValueError("invalid gate expression") from error
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError("gate expression too complex")
    result = evaluate(tree.body, {"stock": stock, "units": units})
    if type(result) is not bool:
        raise ValueError("gate must return a boolean")
    return result


def correct(stock, units):
    return 1 <= units <= stock


def checks(text):
    try:
        rows = json.loads(text)
    except (RecursionError, TypeError) as error:
        raise ValueError("invalid check data") from error
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty list of checks")
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError("expected [stock, units, expected]")
        stock, units, expected = row
        if not digit(stock) or not digit(units) or correct(stock, units) is not expected:
            raise ValueError("check fails the reference or has invalid input")
    return rows


def mutations(text):
    rows = checks(text)
    return {
        "strict_limit": any((1 <= units < stock) != expected for stock, units, expected in rows),
        "zero": any((0 <= units <= stock) != expected for stock, units, expected in rows),
        "oversell": any((1 <= units <= stock + 1) != expected for stock, units, expected in rows),
    }


def verify_red(files):
    tests = checks(files["checks.json"])
    if all(gate(files["gate.expr"], stock, units) == expected for stock, units, expected in tests):
        raise ValueError("fixture has no failing check for the starting gate")


def verify_gate(expression):
    for stock, units in product(range(10), repeat=2):
        if gate(expression, stock, units) != correct(stock, units):
            raise ValueError(f"incorrect result for stock={stock}, units={units}")
