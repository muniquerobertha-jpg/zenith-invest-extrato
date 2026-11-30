"""Leitor de OFX (versões 1.x SGML e 2.x XML)."""
from __future__ import annotations

import re

from ..money import AmountParseError, parse_amount
from .common import ParsedTransaction, ParseError, ParseResult, decode_text, parse_date

_TAG = re.compile(r"<([A-Z0-9.]+)>([^<\r\n]*)", re.I)


def _val(block: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>\s*([^<\r\n]*)", block, re.I)
    if not m:
        return None
    v = m.group(1).strip()
    return v or None


def parse_ofx(data: bytes) -> ParseResult:
    text = decode_text(data)
    if "<OFX" not in text.upper():
        raise ParseError("O arquivo não parece ser um OFX válido (bloco <OFX> não encontrado).")
    res = ParseResult(format="OFX", method="leitura estruturada (OFX)")
    up = text
    res.institution = _val(up, "ORG") or _val(up, "BANKID")
    res.account_id = _val(up, "ACCTID")
    ds, de = _val(up, "DTSTART"), _val(up, "DTEND")
    res.period_start = parse_date(ds[:8])[0] if ds else None
    res.period_end = parse_date(de[:8])[0] if de else None

    ledger = re.search(r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|<AVAILBAL>|</STMTRS>|$)", up, re.I | re.S)
    if ledger:
        amt = _val(ledger.group(1), "BALAMT")
        dt = _val(ledger.group(1), "DTASOF")
        if amt:
            try:
                res.statement_balance_cents = parse_amount(amt, decimal_hint="." if "," not in amt else ",")
                res.statement_balance_date = parse_date(dt[:8])[0] if dt else None
            except AmountParseError:
                res.warnings.append("O saldo informado no OFX não pôde ser lido.")

    blocks = re.findall(r"<STMTTRN>(.*?)(?=</STMTTRN>|<STMTTRN>|</BANKTRANLIST>)", up, re.I | re.S)
    if not blocks:
        res.warnings.append("Nenhuma movimentação encontrada no OFX.")
    for i, b in enumerate(blocks, start=1):
        name = _val(b, "NAME") or ""
        memo = _val(b, "MEMO") or ""
        desc = " — ".join(x for x in (name, memo) if x) if name and memo and name not in memo else (memo or name)
        tx = ParsedTransaction(description=desc or "(sem descrição no arquivo)", row_ref=f"movimento {i}")
        if not desc:
            tx.issues.append("O arquivo não traz descrição para este lançamento.")
        dt = _val(b, "DTPOSTED") or _val(b, "DTUSER")
        tx.date = parse_date(dt[:8])[0] if dt else None
        if tx.date is None:
            tx.issues.append("Data não identificada.")
        amt = _val(b, "TRNAMT")
        try:
            tx.amount_cents = parse_amount(amt, decimal_hint="," if amt and "," in amt and "." not in amt else ".")
        except AmountParseError:
            tx.issues.append("Valor não identificado.")
        tx.external_id = _val(b, "FITID")
        tx.kind_hint = _val(b, "TRNTYPE")
        tx.raw = {k.upper(): v.strip() for k, v in _TAG.findall(b) if v.strip()}
        res.transactions.append(tx)
    return res
