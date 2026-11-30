"""Utilidades monetárias com precisão decimal.

Regra do projeto: valores são armazenados como inteiros em centavos e
convertidos para Decimal apenas para exibição ou cálculo de percentuais.
Nunca usamos float para dinheiro.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")


class AmountParseError(ValueError):
    pass


_NUM_CLEAN = re.compile(r"[^\d,.\-+()]")


def parse_amount(raw: str | int | float | Decimal | None, *, decimal_hint: str | None = None) -> int:
    """Converte um texto de valor (formato brasileiro ou internacional) em centavos.

    Aceita: "1.234,56", "-1.234,56", "1,234.56", "1234.56", "(123,45)", "R$ 10,00",
    "10,00 D", "10,00-" (sufixo de débito usado por alguns bancos).
    decimal_hint: "," ou "." quando o formato do arquivo já é conhecido.
    """
    if raw is None:
        raise AmountParseError("valor vazio")
    if isinstance(raw, bool):
        raise AmountParseError("valor inválido")
    if isinstance(raw, int):
        return raw * 100
    if isinstance(raw, Decimal):
        return to_cents(raw)
    if isinstance(raw, float):
        # Planilhas podem entregar float; repr curto evita 0.1+0.2.
        return to_cents(Decimal(repr(raw)))

    text = str(raw).strip()
    if not text:
        raise AmountParseError("valor vazio")
    negative = False
    upper = text.upper()
    # Indicadores de débito/crédito por sufixo.
    m = re.search(r"\s*([DC])\s*$", upper)
    if m and re.search(r"\d", upper[: m.start()]):
        negative = m.group(1) == "D"
        text = text[: m.start()]
    text = text.replace("R$", "").replace(" ", " ").strip()
    if text.endswith("-") and not text.startswith("-"):
        negative = not negative
        text = text[:-1]
    if text.startswith("(") and text.endswith(")"):
        negative = not negative
        text = text[1:-1]
    text = _NUM_CLEAN.sub("", text.replace(" ", ""))
    if text.startswith("+"):
        text = text[1:]
    if text.startswith("-"):
        negative = not negative
        text = text[1:]
    if not text or not re.search(r"\d", text):
        raise AmountParseError(f"valor não reconhecido: {raw!r}")

    sep = decimal_hint
    if sep is None:
        last_comma, last_dot = text.rfind(","), text.rfind(".")
        if last_comma == -1 and last_dot == -1:
            sep = None
        elif last_comma > last_dot:
            sep = ","
        else:
            # Ponto como último separador: decimal com 1-2 dígitos depois;
            # com exatamente 3 dígitos depois (ex.: "1.234") é milhar.
            tail = len(text) - last_dot - 1
            if text.count(".") > 1 and "," not in text:
                sep = None  # 1.234.567 -> milhar
            elif tail == 3 and "," not in text:
                # "1.234" é ambíguo; em extratos brasileiros é milhar.
                sep = None
            else:
                sep = "."
    if sep == ",":
        normalized = text.replace(".", "").replace(",", ".")
    elif sep == ".":
        normalized = text.replace(",", "")
    else:
        normalized = text.replace(".", "").replace(",", "")
    if normalized.count(".") > 1:
        raise AmountParseError(f"valor não reconhecido: {raw!r}")
    try:
        value = Decimal(normalized)
    except InvalidOperation as exc:  # pragma: no cover - defensivo
        raise AmountParseError(f"valor não reconhecido: {raw!r}") from exc
    cents = to_cents(value)
    return -cents if negative else cents


def to_cents(value: Decimal) -> int:
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


def cents_to_decimal(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENT)


def format_brl(cents: int | None, *, signed: bool = False) -> str:
    """Formata centavos em reais: 123456 -> 'R$ 1.234,56'."""
    if cents is None:
        return "—"
    negative = cents < 0
    value = abs(cents)
    reais, cent = divmod(value, 100)
    reais_txt = f"{reais:,}".replace(",", ".")
    body = f"R$ {reais_txt},{cent:02d}"
    if negative:
        return f"− {body}"
    if signed and cents > 0:
        return f"+ {body}"
    return body


def percent(part: int, whole: int, places: int = 1) -> Decimal | None:
    """Percentual exato (part/whole*100) arredondado; None se whole == 0."""
    if not whole:
        return None
    q = Decimal(1).scaleb(-places)
    return (Decimal(part) * 100 / Decimal(whole)).quantize(q, rounding=ROUND_HALF_UP)


def format_pct(value: Decimal | None, places: int = 1, signed: bool = False) -> str:
    if value is None:
        return "—"
    q = Decimal(1).scaleb(-places)
    v = Decimal(value).quantize(q, rounding=ROUND_HALF_UP)
    txt = f"{abs(v):.{places}f}".replace(".", ",")
    if v < 0:
        return f"−{txt}%"
    if signed and v > 0:
        return f"+{txt}%"
    return f"{txt}%"
