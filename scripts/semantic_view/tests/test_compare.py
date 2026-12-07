from datetime import date, datetime
from decimal import Decimal

import pytest

from compare import Table, compare, normalize


def test_列の名前と並びが違っても値が同じなら一致する():
    expected = Table(["REGION_NAME", "NET_SALES"], [("ASIA", Decimal("100.50")), ("EUROPE", Decimal("200.25"))])
    actual = Table(["NET_SALES", "REGION"], [(200.25, "EUROPE"), (100.5, "ASIA")])
    result = compare(expected, actual)
    assert result.ok, result.reason
    assert result.mapping == {"REGION_NAME": "REGION", "NET_SALES": "NET_SALES"}


def test_AIが添えた余分な列は無視する():
    expected = Table(["REGION_NAME", "NET_SALES"], [("ASIA", 1), ("EUROPE", 2)])
    actual = Table(["ORDER_YEAR", "REGION", "NET_SALES"], [(1995, "ASIA", 1), (1995, "EUROPE", 2)])
    assert compare(expected, actual).ok


def test_丸めた割り算の結果は許容誤差の中なら一致する():
    expected = Table(["AVG_ORDER_VALUE"], [(Decimal("151234.567891"),)])
    actual = Table(["AVG_ORDER_VALUE"], [(151234.57,)])
    assert compare(expected, actual).ok


def test_指標を取り違えた値は一致しない():
    expected = Table(["SEGMENT", "ORDERING_CUSTOMERS"], [("AUTOMOBILE", 10), ("BUILDING", 20)])
    actual = Table(["SEGMENT", "CUSTOMER_COUNT"], [("AUTOMOBILE", 15), ("BUILDING", 30)])
    result = compare(expected, actual)
    assert not result.ok
    assert "ORDERING_CUSTOMERS" in result.reason


def test_行数が違えば一致しない():
    expected = Table(["REGION_NAME"], [("ASIA",), ("EUROPE",)])
    actual = Table(["REGION"], [("ASIA",)])
    result = compare(expected, actual)
    assert not result.ok
    assert "行数" in result.reason


def test_列ごとには一致しても行の組み合わせが違えば一致しない():
    expected = Table(["REGION_NAME", "NET_SALES"], [("ASIA", 1), ("EUROPE", 2)])
    actual = Table(["REGION", "NET_SALES"], [("ASIA", 2), ("EUROPE", 1)])
    result = compare(expected, actual)
    assert not result.ok
    assert "組み合わせ" in result.reason


def test_first_rows_は先頭の行だけを並びも含めて比べる():
    expected = Table(["NATION_NAME", "AVG_ORDER_VALUE"], [("JAPAN", 3.0)])
    actual = Table(["NATION", "AVG_ORDER_VALUE"], [("JAPAN", 3.0), ("CHINA", 2.0), ("INDIA", 1.0)])
    assert compare(expected, actual, mode="first_rows").ok


def test_first_rows_で先頭が違えば一致しない():
    expected = Table(["NATION_NAME"], [("JAPAN",)])
    actual = Table(["NATION"], [("CHINA",), ("JAPAN",)])
    assert not compare(expected, actual, mode="first_rows").ok


def test_match_columns_で答えの本体だけを比べる():
    expected = Table(["NATION_NAME", "AVG_ORDER_VALUE"], [("JAPAN", 3.0)])
    # AI が平均注文単価を出さず国名だけを返しても、国名が合っていれば正解とする
    actual = Table(["NATION"], [("JAPAN",), ("CHINA",)])
    assert compare(expected, actual, mode="first_rows", match_columns=["nation_name"]).ok


def test_match_columns_に無い列を指定したらエラー():
    with pytest.raises(ValueError):
        compare(Table(["A"], [(1,)]), Table(["A"], [(1,)]), match_columns=["B"])


def test_空の結果どうしは一致する():
    assert compare(Table(["A"], []), Table(["B"], [])).ok


def test_値の正規化():
    assert normalize(Decimal("1.50")) == 1.5
    assert normalize(datetime(1995, 1, 1)) == "1995-01-01"
    assert normalize(date(1995, 1, 1)) == "1995-01-01"
    assert normalize(datetime(1995, 1, 1, 12, 30)) == "1995-01-01T12:30:00"
    assert normalize(" 1995 ") == 1995.0
    assert normalize(" ASIA ") == "ASIA"
    assert normalize(None) is None


def test_日付と年月の文字列は同じ値とみなす():
    expected = Table(["ORDER_MONTH", "N"], [(date(1995, 1, 1), 1)])
    actual = Table(["ORDER_MONTH", "N"], [(datetime(1995, 1, 1), 1)])
    assert compare(expected, actual).ok


def test_NULL_を含む結果も比べられる():
    expected = Table(["REGION_NAME", "N"], [(None, 1), ("ASIA", 2)])
    actual = Table(["REGION", "N"], [("ASIA", 2), (None, 1)])
    assert compare(expected, actual).ok


def test_mode_が不正ならエラー():
    with pytest.raises(ValueError):
        compare(Table(["A"], []), Table(["A"], []), mode="fuzzy")
