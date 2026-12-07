"""AI が作った SQL の結果と、期待する結果（marts から直接集計した値）を突き合わせる。

AI の結果は列の名前・並び・余分な列が毎回変わるので、列の名前では比べない。
期待する結果の列ごとに「値の集まりが同じ列」を AI の結果から探して対応づけ、そのうえで行を比べる。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")

# 既定の許容誤差（相対）。AI が割り算の結果を丸めても一致とみなし、指標の取り違えは見逃さない程度
DEFAULT_REL_TOL = 1e-4


@dataclass
class Table:
    columns: list[str]
    rows: list[tuple]


@dataclass
class Comparison:
    ok: bool
    reason: str = ""
    # 期待する列 → 対応づけた AI の結果の列
    mapping: dict[str, str] = field(default_factory=dict)


def normalize(value):
    """型の違い（Decimal と float、日付と文字列など）を吸収した値にする。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    if isinstance(value, datetime):
        if (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0):
            return value.date().isoformat()
        return value.replace(tzinfo=None).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if _NUMBER.match(text):
        return float(text)
    return text


def _sort_key(value):
    if value is None:
        return (0, 0.0, "")
    if isinstance(value, (bool, float)):
        return (1, float(value), "")
    return (2, 0.0, str(value))


def values_equal(a, b, rel_tol: float = DEFAULT_REL_TOL) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=rel_tol, abs_tol=1e-9)
    return a == b


def _sequences_equal(a: list, b: list, rel_tol: float) -> bool:
    return len(a) == len(b) and all(values_equal(x, y, rel_tol) for x, y in zip(a, b))


def compare(
    expected: Table,
    actual: Table,
    mode: str = "exact",
    match_columns: list[str] | None = None,
    rel_tol: float = DEFAULT_REL_TOL,
) -> Comparison:
    """期待する結果と AI の結果を比べる。

    mode:
      exact       行数が同じで、行の並びを問わず一致すること
      first_rows  AI の結果の先頭の行が、期待する結果と並びも含めて一致すること（「いちばん多いのは？」など）
    match_columns:
      比べる期待する列（省略するとすべて）。AI が添える列が質問によって変わるときに、答えの本体だけを比べる
    """
    if mode not in ("exact", "first_rows"):
        raise ValueError(f"mode は exact か first_rows です: {mode!r}")

    expected_rows = [tuple(normalize(v) for v in row) for row in expected.rows]
    actual_rows = [tuple(normalize(v) for v in row) for row in actual.rows]

    if mode == "first_rows":
        if len(actual_rows) < len(expected_rows):
            return Comparison(False, f"行が足りない（期待 {len(expected_rows)} 行以上、実際 {len(actual_rows)} 行）")
        actual_rows = actual_rows[: len(expected_rows)]
    elif len(actual_rows) != len(expected_rows):
        return Comparison(False, f"行数が違う（期待 {len(expected_rows)} 行、実際 {len(actual_rows)} 行）")

    upper_columns = [c.upper() for c in expected.columns]
    targets = [c.upper() for c in (match_columns or expected.columns)]
    missing = [c for c in targets if c not in upper_columns]
    if missing:
        raise ValueError(f"match_columns に期待する結果に無い列があります: {missing}")
    expected_indexes = [upper_columns.index(c) for c in targets]

    # 期待する列ごとに、値の集まりが同じ AI の結果の列を探す
    used: set[int] = set()
    actual_indexes: list[int] = []
    mapping: dict[str, str] = {}
    for column, e_index in zip(targets, expected_indexes):
        e_values = sorted((row[e_index] for row in expected_rows), key=_sort_key)
        found = None
        for a_index in range(len(actual.columns)):
            if a_index in used:
                continue
            a_values = sorted((row[a_index] for row in actual_rows), key=_sort_key)
            if _sequences_equal(e_values, a_values, rel_tol):
                found = a_index
                break
        if found is None:
            return Comparison(False, f"列 {column} と同じ値を持つ列が AI の結果に無い（AI の列: {', '.join(actual.columns)}）", mapping)
        used.add(found)
        actual_indexes.append(found)
        mapping[column] = actual.columns[found]

    # 列ごとには一致していても、行の組み合わせが違うことがあるので行で比べる
    e_projected = [tuple(row[i] for i in expected_indexes) for row in expected_rows]
    a_projected = [tuple(row[i] for i in actual_indexes) for row in actual_rows]
    if mode == "exact":
        e_projected.sort(key=lambda r: tuple(_sort_key(v) for v in r))
        a_projected.sort(key=lambda r: tuple(_sort_key(v) for v in r))
    for e_row, a_row in zip(e_projected, a_projected):
        if not _sequences_equal(list(e_row), list(a_row), rel_tol):
            return Comparison(False, f"行の組み合わせが違う（期待 {e_row}、実際 {a_row}）", mapping)
    return Comparison(True, "", mapping)
