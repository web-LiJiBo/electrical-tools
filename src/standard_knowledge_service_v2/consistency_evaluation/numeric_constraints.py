"""复制并整理自 lunwen/evaluate_consistency.py 的数值约束算法。"""

from __future__ import annotations

import math
import re
from decimal import Decimal

from .models import NumericConstraint

UNIT_FACTORS = {
    "pc": ("c", 1e-12), "nc": ("c", 1e-9), "μv": ("v", 1e-6),
    "μa": ("a", 1e-6), "μs": ("s", 1e-6), "min": ("s", 60.0),
    "m/s": ("m/s", 1.0), "km/h": ("m/s", 1 / 3.6),
    "kv": ("v", 1000.0), "v": ("v", 1.0), "mw": ("w", 1_000_000.0), "kw": ("w", 1000.0),
    "w": ("w", 1.0), "mm": ("m", 0.001), "cm": ("m", 0.01), "m": ("m", 1.0),
    "ms": ("s", 0.001), "s": ("s", 1.0), "%": ("%", 1.0), "k": ("k", 1.0), "℃": ("℃", 1.0),
    "ma": ("a", 0.001), "a": ("a", 1.0), "ka": ("a", 1000.0),
    "mω": ("ω", 0.001), "ω": ("ω", 1.0), "kω": ("ω", 1000.0), "hz": ("hz", 1.0),
}
OP_SYNONYMS = {
    "不应超过": "<=", "应不超过": "<=", "不应低于": ">=", "不应高于": "<=",
    "不应小于": ">=", "不应大于": "<=",
    "<=": "<=", ">=": ">=", "不超过": "<=", "不得超过": "<=", "超过": ">",
    "不低于": ">=", "不得低于": ">=", "不高于": "<=", "不得高于": "<=",
    "不大于": "<=", "不得大于": "<=", "小于等于": "<=", "至多": "<=", "≤": "<=",
    "不小于": ">=", "不得小于": ">=", "大于等于": ">=", "至少": ">=", "≥": ">=",
    "小于": "<", "低于": "<", "<": "<", "大于": ">", "高于": ">", ">": ">",
    "等于": "=", "为": "=", "=": "=",
}


def _normalise(value: float, unit: str) -> tuple[float, str]:
    if unit in ("MΩ", "Mω", "mW", "mV", "MA"):
        canonical, factor = {"MΩ": ("ω", 1e6), "Mω": ("ω", 1e6), "mW": ("w", .001),
                             "mV": ("v", .001), "MA": ("a", 1e6)}[unit]
        return value * factor, canonical
    canonical, factor = UNIT_FACTORS.get(unit.lower(), (unit.lower(), 1.0))
    # Convert before rounding to binary float: 5 pC and 0.005 nC must coincide.
    number = Decimal(str(value))
    result = number / Decimal("3.6") if unit.lower() == "km/h" else number * Decimal(str(factor))
    return float(result), canonical


def extract_numeric_constraints(text: str) -> list[NumericConstraint]:
    candidates: list[NumericConstraint] = []
    operators = "|".join(sorted(map(re.escape, OP_SYNONYMS), key=len, reverse=True))
    text = (text or "").replace("µ", "μ").replace("°C", "℃").replace("％", "%")
    units = r"km/h|m/s|pC|nC|μV|μA|μs|min|kV|mV|V|MW|kW|W|kA|mA|A|kΩ|mΩ|Ω|Hz|mm|cm|ms|m|s|%|K|℃"
    suffix = rf"(?:\s*(?P<unit>{units}))?(?!\s*[A-Za-zΩ℃%/]|\d|\.\d)"
    pattern = re.compile(rf"(?P<op>{operators})\s*(?P<value>[+-]?\d+(?:\.\d+)?){suffix}", re.I)
    ranges = re.compile(rf"(?<![\d.])(?P<low>[+-]?\d+(?:\.\d+)?)\s*(?:至|到|~|—|-)\s*(?P<high>[+-]?\d+(?:\.\d+)?){suffix}", re.I)
    intervals = [m for m in ranges.finditer(text or "")
                 if m.group("unit") or not re.fullmatch(r"\d+[-—](?:19|20)\d{2}", m.group().strip())]
    for match in pattern.finditer(text or ""):
        if any(m.start() == match.start("value") for m in intervals):
            continue
        value, unit = _normalise(float(match.group("value")), match.group("unit") or "")
        candidates.append(NumericConstraint(OP_SYNONYMS[match.group("op")], value, unit))
    for match in intervals:
        low, unit = _normalise(float(match.group("low")), match.group("unit") or "")
        high, _ = _normalise(float(match.group("high")), match.group("unit") or "")
        candidates.append(NumericConstraint("range", low, unit, high))
    return candidates


def _interval(item: NumericConstraint) -> tuple[float, float]:
    if item.operator in ("<=", "<"):
        return -math.inf, item.value
    if item.operator in (">=", ">"):
        return item.value, math.inf
    if item.operator == "range":
        return item.value, item.upper_value if item.upper_value is not None else item.value
    return item.value, item.value


def single_constraint_similarity(left: NumericConstraint, right: NumericConstraint) -> float:
    if left.unit != right.unit:
        return 0.0
    l_low, l_high = _interval(left)
    r_low, r_high = _interval(right)
    low, high = max(l_low, r_low), min(l_high, r_high)
    if low > high or (low == high and any(
            item.operator in ("<", ">") and item.value == low for item in (left, right))):
        return 0.0
    if left.operator == right.operator and left.value == right.value and left.upper_value == right.upper_value:
        return 1.0
    if left.operator == right.operator == "range":
        return (high - low) / (max(l_high, r_high) - min(l_low, r_low))
    finite = [abs(v) for v in (left.value, right.value, left.upper_value, right.upper_value) if v is not None and math.isfinite(v)]
    scale = max(finite or [1.0])
    distance = abs(left.value - right.value) / (scale or 1.0)
    ceiling = 1.0 if left.operator == right.operator else 0.9
    return min(ceiling, max(0.5, 1.0 - distance))


def compare_constraints(left, right):
    """Return the bidirectional score and explicit conflicts independently."""
    if not left and not right:
        return 1.0, False
    if not left or not right:
        return 0.0, False
    matrix = [[single_constraint_similarity(a, b) for b in right] for a in left]
    forward = [max(row) for row in matrix]
    backward = [max(column) for column in zip(*matrix)]
    score = (sum(forward) / len(left) + sum(backward) / len(right)) / 2
    # A disjoint constraint cannot be averaged away by matching other quantities.
    shared = {a.unit for a in left} & {b.unit for b in right}
    conflict = any(item.unit in shared and best == 0 for items, scores in
                   ((left, forward), (right, backward)) for item, best in zip(items, scores))
    return score, conflict or score < .5


def numeric_constraint_similarity(left_text: str, right_text: str) -> float:
    return compare_constraints(extract_numeric_constraints(left_text), extract_numeric_constraints(right_text))[0]
