"""Leitura de extratos em tabela (CSV e XLSX).

Identifica a linha de cabeçalho, mapeia as colunas (data, descrição, valor,
crédito/débito, saldo, tipo) e converte cada linha sem inventar dados.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime

from ..money import AmountParseError, parse_amount
from .common import (
    ParsedTransaction,
    ParseError,
    ParseResult,
    decode_text,
    is_balance_row,
    norm,
    parse_date,
)

COLS = {
    "date": ["data lancamento", "data do lancamento", "data movimento", "data mov", "data", "dt lancamento", "dt.", "dt", "date", "lancamento em"],
    "description": ["descricao", "historico", "lancamento", "detalhes", "estabelecimento", "memo", "description", "titulo", "identificacao", "movimentacao"],
    "amount": ["valor (r$)", "valor r$", "valor", "montante", "quantia", "amount", "vlr"],
    "credit": ["credito", "entrada", "entradas", "creditos", "credit"],
    "debit": ["debito", "saida", "saidas", "debitos", "debit"],
    "balance": ["saldo (r$)", "saldo r$", "saldo", "balance"],
    "type": ["tipo", "d/c", "c/d", "natureza", "sinal", "type"],
    "doc": ["documento", "doc", "n documento", "numero documento", "identificador", "id"],
}


def _match_col(header: str, key: str) -> int:
    h = norm(header).strip(" :")
    best = 0
    for i, alias in enumerate(COLS[key]):
        if h == alias:
            return 100 - i
        if alias in h and len(alias) >= 4:
            best = max(best, 50 - i)
    return best


def _map_header(row: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    used: set[int] = set()
    order = ["date", "balance", "credit", "debit", "amount", "type", "description", "doc"]
    for key in order:
        scores = [(_match_col(str(c or ""), key), idx) for idx, c in enumerate(row) if idx not in used]
        scores = [s for s in scores if s[0] > 0]
        if scores:
            score, idx = max(scores)
            # "data" só vale como data se não for "data de saldo" etc.
            mapping[key] = idx
            used.add(idx)
    has_value = "amount" in mapping or ("credit" in mapping or "debit" in mapping)
    if "date" in mapping and has_value and "description" in mapping:
        return mapping
    return None


def _cell(row, idx):
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _detect_decimal(rows: list[list], cols: list[int]) -> str | None:
    comma = dot = 0
    for r in rows[:200]:
        for c in cols:
            v = _cell(r, c)
            if not isinstance(v, str):
                continue
            if re.search(r",\d{2}(\D|$)", v):
                comma += 1
            elif re.search(r"\.\d{2}(\D|$)", v):
                dot += 1
    if comma > dot:
        return ","
    if dot > comma:
        return "."
    return None


def parse_rows(rows: list[list], *, fmt: str, method: str, max_rows: int) -> ParseResult:
    res = ParseResult(format=fmt, method=method)
    header_idx, mapping = None, None
    for i, row in enumerate(rows[:40]):
        m = _map_header([str(c) if c is not None else "" for c in row])
        if m:
            header_idx, mapping = i, m
            break
    if mapping is None:
        raise ParseError(
            "Não encontramos as colunas de data, descrição e valor. Confira se o arquivo é um extrato "
            "com cabeçalho (ex.: Data; Descrição; Valor)."
        )
    header = rows[header_idx]
    data_rows = rows[header_idx + 1 :]
    if len(data_rows) > max_rows:
        raise ParseError(f"O arquivo tem mais de {max_rows} linhas. Divida o extrato em períodos menores.")
    value_cols = [mapping[k] for k in ("amount", "credit", "debit", "balance") if k in mapping]
    hint = _detect_decimal(data_rows, value_cols)

    # Metadados antes do cabeçalho (ex.: "Agência/Conta", banco).
    for r in rows[:header_idx]:
        line = " ".join(str(c) for c in r if c not in (None, ""))
        n = norm(line)
        if not res.account_id:
            m = re.search(r"conta[^\d]{0,15}([\d][\d\-./ ]{3,20})", n)
            if m:
                res.account_id = m.group(1).strip()
        if not res.institution:
            m = re.search(r"\b(banco [a-z ]{2,30}?(?= s\.?a|[;,.]|$)|itau|bradesco|santander|caixa|nubank|inter|sicoob|sicredi|c6|btg)\b", n)
            if m:
                res.institution = m.group(1).strip().title()

    for offset, row in enumerate(data_rows, start=header_idx + 2):
        if not any(v not in (None, "") for v in row):
            continue
        raw = {str(header[i] if i < len(header) else f"col{i}"): (str(v) if v is not None else "") for i, v in enumerate(row)}
        desc = _cell(row, mapping.get("description"))
        desc = str(desc) if desc is not None else ""
        date_raw = _cell(row, mapping.get("date"))
        d, _ = parse_date(date_raw)
        amount = None
        issues: list[str] = []

        def amt(key):
            v = _cell(row, mapping.get(key)) if key in mapping else None
            if v in (None, "", "-"):
                return None
            return parse_amount(v, decimal_hint=hint)

        try:
            if "amount" in mapping and _cell(row, mapping["amount"]) not in (None, ""):
                amount = amt("amount")
                t = _cell(row, mapping.get("type")) if "type" in mapping else None
                if t is not None and amount is not None:
                    tn = norm(str(t))
                    if tn in ("d", "debito", "saida", "-") or tn.startswith("deb"):
                        amount = -abs(amount)
                    elif tn in ("c", "credito", "entrada", "+") or tn.startswith("cred"):
                        amount = abs(amount)
            else:
                c, db = amt("credit"), amt("debit")
                if c and db:
                    issues.append("A linha tem crédito e débito ao mesmo tempo; confira o valor.")
                    amount = abs(c) - abs(db)
                elif c is not None:
                    amount = abs(c)
                elif db is not None:
                    amount = -abs(db)
        except AmountParseError:
            issues.append("Valor não identificado.")
        balance = None
        if "balance" in mapping:
            try:
                balance = amt("balance")
            except AmountParseError:
                pass

        if is_balance_row(desc):
            # Linha de saldo informativo: guarda como saldo, não como movimentação.
            res.ignored_balance_rows += 1
            val = balance if balance is not None else amount
            if val is not None and not res.transactions and res.opening_balance_cents is None:
                res.opening_balance_cents, res.opening_balance_date = val, d  # saldo antes das movimentações
            elif val is not None and d is not None:
                if res.statement_balance_date is None or d >= res.statement_balance_date:
                    res.statement_balance_cents, res.statement_balance_date = val, d
            continue
        if d is None and amount is None:
            # Sem data e sem valor: não é lançamento, mas a linha é registrada para conferência.
            texto = " | ".join(str(v).strip() for v in row if v not in (None, "") and str(v).strip())
            if texto:
                res.unparsed.append({"ref": f"linha {offset}", "texto": texto[:300]})
            continue
        if d is None:
            issues.append("Data não identificada.")
        if amount is None and "Valor não identificado." not in issues:
            issues.append("Valor não identificado.")
        if not desc:
            issues.append("Sem descrição no arquivo.")
            desc = "(sem descrição no arquivo)"
        tx = ParsedTransaction(
            description=desc, date=d, amount_cents=amount, balance_cents=balance,
            row_ref=f"linha {offset}", issues=issues, raw=raw,
        )
        doc = _cell(row, mapping.get("doc")) if "doc" in mapping else None
        if doc:
            tx.external_id = str(doc)
        res.transactions.append(tx)

    if res.unparsed:
        res.warnings.append(
            f"{len(res.unparsed)} linha(s) do arquivo não têm data nem valor e não viraram lançamento. "
            "Confira a lista na revisão."
        )
    if res.ignored_balance_rows:
        res.warnings.append(
            f"{res.ignored_balance_rows} linha(s) de saldo informativo (ex.: \"Saldo anterior\") foram usadas "
            "apenas como referência de saldo e não contam como movimentação."
        )
    _finalize_period(res)
    _balance_from_rows(res)
    return res


def _finalize_period(res: ParseResult) -> None:
    dates = [t.date for t in res.transactions if t.date]
    if dates:
        res.period_start = res.period_start or min(dates)
        res.period_end = res.period_end or max(dates)


def _balance_from_rows(res: ParseResult) -> None:
    """Se as linhas trazem saldo, o saldo mais recente vira o saldo do documento."""
    with_bal = [t for t in res.transactions if t.balance_cents is not None and t.date]
    if with_bal:
        pos = {id(t): i for i, t in enumerate(res.transactions)}
        last = max(with_bal, key=lambda t: (t.date, pos[id(t)]))
        if res.statement_balance_date is None or last.date >= res.statement_balance_date:
            res.statement_balance_cents, res.statement_balance_date = last.balance_cents, last.date


def parse_csv(data: bytes, *, max_rows: int) -> ParseResult:
    text = decode_text(data)
    if "\x00" in text:
        raise ParseError("O arquivo CSV contém caracteres binários e não pode ser lido.")
    sample = text[:20000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [row for _, row in zip(range(max_rows + 50), reader)]
    return parse_rows(rows, fmt="CSV", method="leitura estruturada (CSV)", max_rows=max_rows)


def _check_xlsx_zip(data: bytes) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ParseError("O arquivo XLSX está corrompido ou não é uma planilha válida.") from exc
    names = zf.namelist()
    if "[Content_Types].xml" not in names or not any(n.startswith("xl/") for n in names):
        raise ParseError("O arquivo não é uma planilha XLSX válida.")
    total = sum(i.file_size for i in zf.infolist())
    if total > 200 * 1024 * 1024 or len(names) > 2000:
        raise ParseError("A planilha é grande demais ou tem estrutura suspeita e foi recusada por segurança.")
    if any(n.lower().endswith(("vbaproject.bin",)) for n in names):
        raise ParseError("Planilhas com macros não são aceitas por segurança.")


def parse_xlsx(data: bytes, *, max_rows: int) -> ParseResult:
    _check_xlsx_zip(data)
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError("Não foi possível abrir a planilha XLSX.") from exc
    last_error = None
    try:
        for ws in wb.worksheets:
            rows = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i > max_rows + 50:
                    break
                rows.append([_xl(v) for v in row])
            try:
                res = parse_rows(rows, fmt="XLSX", method=f"leitura estruturada (XLSX, aba \"{ws.title}\")", max_rows=max_rows)
                return res
            except ParseError as exc:
                last_error = exc
    finally:
        wb.close()
    raise last_error or ParseError("Nenhuma aba da planilha contém um extrato reconhecível.")


def _xl(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return v  # mantém float; parse_amount trata via repr
    return v
