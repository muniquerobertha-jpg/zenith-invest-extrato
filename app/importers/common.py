"""Estruturas e utilidades comuns aos leitores de extrato."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

MONTHS_PT = {
    "jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
    "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12,
    "feb": 2, "apr": 4, "may": 5, "aug": 8, "sep": 9, "oct": 10, "dec": 12,
}


class ParseError(ValueError):
    """Erro de leitura com mensagem compreensível para o usuário."""


@dataclass
class ParsedTransaction:
    description: str
    date: date | None = None
    amount_cents: int | None = None
    balance_cents: int | None = None
    row_ref: str = ""
    external_id: str | None = None   # FITID no OFX
    kind_hint: str | None = None     # tipo informado pelo banco (ex.: DEBIT/CREDIT)
    issues: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)


@dataclass
class ParseResult:
    format: str
    method: str
    transactions: list[ParsedTransaction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    institution: str | None = None
    account_id: str | None = None
    statement_balance_cents: int | None = None
    statement_balance_date: date | None = None
    period_start: date | None = None
    period_end: date | None = None
    ignored_balance_rows: int = 0
    opening_balance_cents: int | None = None
    opening_balance_date: date | None = None
    # Linhas com conteúdo que não puderam ser interpretadas como lançamento nem como saldo.
    # Nunca são descartadas em silêncio: aparecem na revisão para a pessoa conferir.
    unparsed: list[dict] = field(default_factory=list)


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def norm(text: str) -> str:
    """Minúsculas, sem acentos e com espaços simples."""
    return re.sub(r"\s+", " ", strip_accents(text or "").lower()).strip()


_DATE_PATTERNS = [
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})"), "ymd"),
    (re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})"), "dmy"),
    (re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})(?!\d)"), "dmy2"),
    (re.compile(r"^(\d{4})(\d{2})(\d{2})"), "ymd8"),
    (re.compile(r"^(\d{1,2})\s*(?:de\s+)?([a-zç]{3})[a-zç]*\.?\s*(?:de\s+)?(\d{4})", re.I), "dMy"),
]


def parse_date(value, *, default_year: int | None = None) -> tuple[date | None, bool]:
    """Converte para date. Retorna (data, ano_inferido)."""
    if value is None or value == "":
        return None, False
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    text = str(value).strip()
    for rx, kind in _DATE_PATTERNS:
        m = rx.match(text)
        if not m:
            continue
        try:
            if kind == "ymd" or kind == "ymd8":
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), False
            if kind == "dmy":
                return date(int(m.group(3)), int(m.group(2)), int(m.group(1))), False
            if kind == "dmy2":
                return date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))), False
            if kind == "dMy":
                mon = MONTHS_PT.get(strip_accents(m.group(2)).lower()[:3])
                if mon:
                    return date(int(m.group(3)), mon, int(m.group(1))), False
        except ValueError:
            return None, False
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})(?![/.\-]?\d)", text)
    if m and default_year:
        try:
            return date(default_year, int(m.group(2)), int(m.group(1))), True
        except ValueError:
            return None, False
    m = re.match(r"^(\d{1,2})\s*([a-zç]{3})(?![a-z])", text, re.I)
    if m and default_year:
        mon = MONTHS_PT.get(strip_accents(m.group(2)).lower()[:3])
        if mon:
            try:
                return date(default_year, mon, int(m.group(1))), True
            except ValueError:
                return None, False
    return None, False


BALANCE_ROW = re.compile(
    r"^\s*(saldo\s+(anterior|do\s+dia|final|inicial|disponivel|total|atual|em\s+\d|bloqueado|em\s+conta)|"
    r"s\s*a\s*l\s*d\s*o\b|saldo\b)",
)


def is_balance_row(description: str) -> bool:
    """Linhas informativas de saldo (não são movimentações)."""
    d = norm(description)
    return bool(BALANCE_ROW.match(d)) and not re.search(r"\b(pix|ted|doc|transf|pagto|pagamento|compra)\b", d)


def decode_text(data: bytes) -> str:
    """Decodifica arquivos de texto de bancos sem adivinhação estatística.

    Ordem: UTF-16 (só com BOM), UTF-8 (com ou sem BOM), Windows-1252 (padrão dos bancos
    brasileiros) e, por fim, Latin-1, que aceita qualquer byte. A detecção estatística foi
    removida porque confundia Windows-1252 com outras codificações e corrompia acentos.
    """
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")
