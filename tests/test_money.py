from decimal import Decimal

import pytest

from app.money import AmountParseError, format_brl, format_pct, parse_amount, percent


@pytest.mark.parametrize("raw,cents", [
    ("1.234,56", 123456), ("-1.234,56", -123456), ("1,234.56", 123456), ("1234.56", 123456),
    ("(123,45)", -12345), ("R$ 10,00", 1000), ("10,00 D", -1000), ("10,00 C", 1000), ("10,00-", -1000),
    ("0,01", 1), ("-0,10", -10), ("1.000.000,00", 100000000), ("45.9", 4590), ("1.234", 123400),
    ("−50,00", -5000), (" +7,5 ", 750), (Decimal("0.1") + Decimal("0.2"), 30), (0.1 + 0.2, 30), (-99.9, -9990), (12, 1200),
])
def test_parse_amount(raw, cents):
    if isinstance(raw, str):
        raw = raw.replace("−", "-")
    assert parse_amount(raw) == cents


def test_parse_amount_hint():
    assert parse_amount("1.234", decimal_hint=".") == 123
    assert parse_amount("1.234,5", decimal_hint=",") == 123450


@pytest.mark.parametrize("raw", ["", "abc", None, "--", "1.2.3,4.5"])
def test_parse_amount_invalid(raw):
    with pytest.raises(AmountParseError):
        parse_amount(raw)


def test_format_brl():
    assert format_brl(123456) == "R$ 1.234,56"
    assert format_brl(-5) == "− R$ 0,05"
    assert format_brl(100, signed=True) == "+ R$ 1,00"
    assert format_brl(0) == "R$ 0,00"
    assert format_brl(None) == "—"


def test_percent_exact():
    assert percent(1, 3) == Decimal("33.3")
    assert percent(2, 3) == Decimal("66.7")
    assert percent(5, 0) is None
    assert format_pct(Decimal("12.345"), 2) == "12,35%"
    assert format_pct(Decimal("-1.5"), 1) == "−1,5%"


def test_sum_has_no_float_drift():
    # 10 lançamentos de R$ 0,10 somam exatamente R$ 1,00.
    assert sum(parse_amount("0,10") for _ in range(10)) == 100
