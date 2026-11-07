"""Independent N01 grader. No model and no execution of submitted expressions."""
import ast
from fractions import Fraction
import operator
import re
import unicodedata

OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def quantity(node):
    if isinstance(node, ast.Constant) and type(node.value) is int and 0 <= node.value <= 100:
        return Fraction(node.value)
    if not isinstance(node, ast.BinOp) or type(node.op) not in OPERATORS:
        raise ValueError('not a bounded arithmetic expression')
    return OPERATORS[type(node.op)](quantity(node.left), quantity(node.right))


def equation(line, label, unit, answer, op):
    normalized = ''.join(unicodedata.normalize('NFKC', line).split()).replace('×', '*').replace('÷', '/')
    match = re.fullmatch(label + r'[=:]([0-9()+*/.-]{1,80})=([0-9]+(?:\.0+)?)' + unit + r'[。.]?', normalized)
    if not match:
        return False
    try:
        node = ast.parse(match[1], mode='eval').body
        if quantity(node) != answer or Fraction(match[2]) != answer or not isinstance(node.op, op):
            return False
        if op is ast.Mult:
            return sorted([quantity(node.left), quantity(node.right)]) == [2, 3]
        return (quantity(node.left) == 6 and isinstance(node.right, ast.BinOp) and isinstance(node.right.op, ast.Add)
                and quantity(node.right.left) == quantity(node.right.right) == 3)
    except (AttributeError, ValueError, SyntaxError, ZeroDivisionError, RecursionError):
        return False


def grade(output, tool_calls):
    lines = output.strip().splitlines()
    measurements = {'two_lines': len(lines) == 2, 'distance': False, 'average_speed': False, 'zero_tools': tool_calls == 0}
    if len(lines) == 2:
        measurements['distance'] = equation(lines[0], '总路程', '(?:米|m)', 6, ast.Mult)
        measurements['average_speed'] = equation(lines[1], '全程平均速度', '(?:米/秒|m/s)', 1, ast.Div)
    return {'checks': measurements, 'reward': int(all(measurements.values()))}
