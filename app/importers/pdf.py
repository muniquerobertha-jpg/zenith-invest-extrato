"""Leitor de extratos em PDF: texto selecionável e, quando necessário, OCR.

Estratégia:
1. Extrai o texto de cada página (pdfplumber).
2. Se uma página não tem texto (digitalizada), aplica OCR em português (Tesseract).
3. Reconhece linhas que começam com data e terminam com valor(es).
4. Quando o extrato traz saldo por linha, usa a diferença entre saldos para
   confirmar se cada valor é entrada ou saída.
Tudo que não puder ser confirmado é marcado para revisão; nada é inventado.
"""
from __future__ import annotations

import io
import re
from datetime import date

from ..money import AmountParseError, parse_amount
from .common import ParsedTransaction, ParseError, ParseResult, is_balance_row, norm, parse_date

AMOUNT = r"(?:R\$\s*)?[-−]?\(?\d{1,3}(?:[.\s]\d{3})*,\d{2}\)?\s?(?:[-−]|[DC](?![a-zA-Z]))?"
AMOUNT_RX = re.compile(AMOUNT)
DATE_START = re.compile(
    r"^\s*(\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?|\d{1,2}\s*(?:de\s+)?(?:jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)[a-z]*\.?(?:\s*(?:de\s+)?\d{4})?)(?=\s)",
    re.I,
)
TRAILING_AMOUNTS = re.compile(rf"((?:\s+{AMOUNT}){{1,3}})\s*$")

OUT_WORDS = re.compile(r"\b(compra|pagamento|pagto|pag |debito|deb |saque|tarifa|tar |iof|enviad[oa]|env |transf(?:erencia)? enviada|pix enviado|boleto|anuidade|aplicacao|aporte)\b")
IN_WORDS = re.compile(r"\b(recebid[oa]|rec |credito|salario|deposito|estorno|resgate|rendimento|reembolso|pix recebido|ted recebida|remuneracao)\b")


def _year_hint(text: str) -> tuple[int | None, bool]:
    """Retorna (ano, confiável). Confiável quando vem do período declarado no documento."""
    m = re.search(r"per[ií]odo[^\d]{0,40}\d{1,2}/\d{1,2}/(\d{4})", text, re.I)
    if m:
        return int(m.group(1)), True
    years = re.findall(r"\b\d{1,2}/\d{1,2}/(20\d{2})\b", text)
    if years:
        return int(max(set(years), key=years.count)), len(set(years)) == 1
    m = re.search(r"\b(20\d{2})\b", text)
    return (int(m.group(1)), False) if m else (None, False)


def _period(text: str):
    m = re.search(
        r"(\d{1,2}/\d{1,2}/\d{4})\s*(?:a|até|ate|-|–)\s*(\d{1,2}/\d{1,2}/\d{4})", text, re.I
    )
    if m:
        return parse_date(m.group(1))[0], parse_date(m.group(2))[0]
    return None, None


def extract_pages(data: bytes, *, max_pages: int, max_ocr_pages: int) -> tuple[list[str], list[int], list[str]]:
    """Retorna (textos por página, páginas com OCR, avisos)."""
    import pdfplumber

    warnings: list[str] = []
    texts: list[str] = []
    ocr_pages: list[int] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:
        msg = str(exc).lower()
        if "password" in msg or "encrypt" in msg:
            raise ParseError("O PDF está protegido por senha. Gere o extrato sem senha no app do banco.") from exc
        raise ParseError("Não foi possível abrir o PDF. O arquivo pode estar corrompido.") from exc
    with pdf:
        if len(pdf.pages) > max_pages:
            raise ParseError(f"O PDF tem {len(pdf.pages)} páginas; o limite é {max_pages}. Envie um período menor.")
        for i, page in enumerate(pdf.pages):
            try:
                t = page.extract_text(x_tolerance=1.5, y_tolerance=3) or ""
            except Exception:
                t = ""
            texts.append(t)
    need_ocr = [i for i, t in enumerate(texts) if len(t.strip()) < 25]
    if need_ocr:
        if len(need_ocr) > max_ocr_pages:
            warnings.append(
                f"O documento tem {len(need_ocr)} páginas sem texto; o OCR foi aplicado só às primeiras {max_ocr_pages}."
            )
            need_ocr = need_ocr[:max_ocr_pages]
        ocr_texts = _ocr(data, need_ocr)
        if len(ocr_texts) < len(need_ocr):
            warnings.append(
                f"O reconhecimento de texto leu {len(ocr_texts)} de {len(need_ocr)} páginas no tempo disponível. "
                "Envie o restante em outro arquivo."
            )
        for i, t in ocr_texts.items():
            texts[i] = t
            ocr_pages.append(i + 1)
    return texts, ocr_pages, warnings


def _ocr(data: bytes, page_indexes: list[int]) -> dict[int, str]:
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise ParseError("O reconhecimento de texto (OCR) não está disponível neste servidor.") from exc
    import time

    lang_cfg = _tesseract_config()
    out = {}
    budget = 80  # segundos no total, para caber no tempo limite do servidor
    start = time.monotonic()
    doc = pdfium.PdfDocument(data)
    try:
        for i in page_indexes:
            remaining = budget - (time.monotonic() - start)
            if remaining < 5:
                break
            page = doc[i]
            img = page.render(scale=300 / 72).to_pil().convert("L")
            try:
                out[i] = pytesseract.image_to_string(img, lang="por", config=lang_cfg, timeout=min(60, remaining))
            except RuntimeError:
                out[i] = ""
    finally:
        doc.close()
    return out


def _tesseract_config() -> str:
    """Usa o idioma português do sistema; se ausente, o modelo incluído no projeto."""
    import pytesseract

    try:
        if "por" in pytesseract.get_languages(config=""):
            return "--psm 6"
    except Exception:
        pass
    from pathlib import Path

    local = Path(__file__).parent / "tessdata"
    return f'--psm 6 --tessdata-dir "{local}"'


def _clean_amount_token(tok: str) -> str:
    return tok.replace("−", "-").strip()


def _is_summary_line(value: str) -> bool:
    """Reconhece totais/resumos mesmo quando o PDF separa data e descrição em linhas."""
    value = norm(value).lstrip("-:| ")
    return bool(re.match(
        r"^(?:total(?:\\s+(?:de|das|dos))?\\s+(?:entradas?|saidas?|creditos?|debitos?|lancamentos?|movimentacoes?)|"
        r"resumo(?:\\s+do\\s+periodo)?|quantidade\\s+de\\s+lancamentos?)\\b",
        value,
    ))


SUMMARY_ROW = re.compile(
    r"\b(total(?:\s+(?:de|das|dos))?\s+(?:entradas?|sa[ií]das?|cr[eé]ditos?|d[eé]bitos?|lan[cç]amentos?|movimenta[cç][oõ]es?)|"
    r"resumo(?:\s+do\s+per[ií]odo)?|quantidade\s+de\s+lan[cç]amentos?|"
    r"saldo\s+(?:inicial|anterior|final|dispon[ií]vel|bloqueado|total))\b",
    re.I,
)


def _detect_institution(text: str) -> str | None:
    n = norm(text)
    banks = (
        ("Banco do Brasil", ("banco do brasil",)),
        ("Caixa Econômica Federal", ("caixa economica federal", "caixa economica")),
        ("Bradesco", ("bradesco",)),
        ("Santander", ("santander",)),
        ("Itaú", ("itau",)),
        ("Nubank", ("nubank", "nu pagamentos")),
        ("Banco Inter", ("banco inter", "intermedium")),
        ("C6 Bank", ("c6 bank", "banco c6")),
        ("Sicoob", ("sicoob",)),
        ("Sicredi", ("sicredi",)),
        ("BTG Pactual", ("btg pactual",)),
        ("Banco Safra", ("banco safra",)),
        ("Banco Original", ("banco original",)),
        ("PagBank", ("pagbank", "pag seguro")),
        ("Mercado Pago", ("mercado pago",)),
        ("PicPay", ("picpay",)),
        ("Banco Pan", ("banco pan", "banco panamericano")),
        ("Banco BMG", ("banco bmg",)),
        ("Banco BV", ("banco bv", "banco votorantim")),
        ("Neon", ("neon pagamentos", "banco neon")),
        ("Stone", ("stone pagamentos", "ton pagamentos")),
        ("BRB", ("banco de brasilia", "brb banco", "brb")),
        ("Cora", ("cora", "cora sociedade de credito")),
        ("Ailos", ("ailos",)),
        ("Banrisul", ("banrisul",)),
        ("Cresol", ("cresol",)),
        ("Unicred", ("unicred",)),
        ("InfinitePay", ("infinitepay", "cloudwalk")),
        ("SumUp", ("sumup",)),
        ("Asaas", ("asaas", "gestao financeira instituicao de pagamento")),
    )
    # Prioriza a instituição emissora indicada no rodapé legal do extrato Nu.
    # O documento pode citar Santander, Caixa, BRB etc. como bancos de origem/destino
    # de transferências; esses nomes não identificam o banco que gerou o PDF.
    if any(marker in n for marker in ("nu pagamentos s.a.", "nu financeira s.a.", "nubank")):
        return "Nubank"
    for label, aliases in banks:
        if any(alias in n for alias in aliases):
            return label
    return None



def _parse_asaas_pages(texts: list[str], year: int | None) -> list[ParsedTransaction]:
    """Parser Asaas: data e descrição podem aparecer em linhas/páginas distintas."""
    out: list[ParsedTransaction] = []
    pending_date = None
    pending_desc = ""
    previous: ParsedTransaction | None = None
    starts = re.compile(r"^(cobranca recebida|taxa |mensageria|transacao via pix|pagamento de conta|estorno)", re.I)

    def amount_at_end(value: str):
        m = re.search(r"(R\$\s*[-−]?\s*\d{1,3}(?:\.\d{3})*,\d{2}[-−]?|R\$\s*[-−]?\s*\d+,\d{2}[-−]?|[-−]\s*\d{1,3}(?:\.\d{3})*,\d{2}|[-−]\s*\d+,\d{2})\s*$", value)
        if not m:
            return None, value
        try:
            return parse_amount(m.group(1).replace("−", "-").replace("R$", "").strip(), decimal_hint=","), value[:m.start()].strip()
        except AmountParseError:
            return None, value

    for pno, page in enumerate(texts, 1):
        for lno, raw in enumerate(page.splitlines(), 1):
            line = re.sub(r"\s+", " ", raw).strip()
            if not line:
                continue
            low = norm(line)
            if low.startswith(("data movimentacoes", "asaas gestao", "cnpj:", "extrato gerado", "saldo inicial", "saldo final")):
                continue
            dm = re.match(r"^(\d{2}/\d{2}/\d{4})\s*(.*)$", line)
            if dm:
                pending_date = parse_date(dm.group(1))[0]
                rest = dm.group(2).strip()
                if not rest:
                    continue
                line = rest
            amount, desc = amount_at_end(line)
            if amount is not None and pending_date:
                description = " ".join(x for x in (pending_desc, desc) if x).strip()
                if description and not is_balance_row(description):
                    out.append(ParsedTransaction(
                        description=description, date=pending_date, amount_cents=amount,
                        row_ref=f"página {pno}, linha {lno}", kind_hint="explicito",
                        raw={"pagina": str(pno), "layout": "asaas", "linha": raw.strip()},
                    ))
                    previous = out[-1]
                pending_desc = ""
                pending_date = None
                continue
            if starts.match(low):
                # Uma nova descrição sem data pode anteceder a linha com data/valor.
                if pending_desc and pending_date:
                    pending_desc += " " + line
                else:
                    pending_desc = line
                continue
            if previous is not None and not dm and len(line) < 70 and not re.search(r"(pagina|saldo|total|extrato|agencia|ouvidoria|www\\.)", low):
                previous.description = (previous.description + " " + line).strip()
                continue
            if pending_date and line:
                pending_desc = (pending_desc + " " + line).strip()
    return out


def _parse_nubank_pages(texts: list[str], warnings: list[str]) -> tuple[list[ParsedTransaction], int | None, int | None]:
    """Lê extratos Nu com cabeçalho diário, resumo por dia e transações multilinha."""
    txs: list[ParsedTransaction] = []
    current_date = None
    opening = closing = None
    ignored = 0
    start_rx = re.compile(
        r"^(transferencia|pagamento|compra|pix|boleto|aplicacao|resgate|rendimento|"
        r"deposito|saque|debito|credito|estorno|recarga|taxa|tarifa)", re.I
    )
    money_rx = re.compile(r"([+\-−]?(?:R\$\s*)?\d{1,3}(?:\.\d{3})*,\d{2}(?:[-−])?|[+\-−]?(?:R\$\s*)?\d+,\d{2}(?:[-−])?)\s*$")

    def signed(desc: str, amount: int, explicit: bool) -> int:
        if explicit:
            return amount
        d = norm(desc)
        if re.search(r"\b(recebid[oa]|resgate|rendimento|deposito|estorno|devolucao)\b", d):
            return abs(amount)
        if re.search(r"\b(enviad[oa]|pagamento|pagto|compra|aplicacao|boleto|saque|fatura|debito)\b", d):
            return -abs(amount)
        return amount

    for pno, page in enumerate(texts, 1):
        for lno, raw in enumerate(page.splitlines(), 1):
            line = re.sub(r"\s+", " ", raw).strip()
            if not line:
                continue
            d = re.match(r"^(\d{1,2})\s+(JAN|FEV|MAR|ABR|MAI|JUN|JUL|AGO|SET|OUT|NOV|DEZ)\s+(\d{4})\b", line, re.I)
            if d:
                current_date = parse_date(d.group(0))[0]
                line = line[d.end():].strip()
                if not line:
                    continue
            low = norm(line)
            if re.search(r"\b(total de entradas|total de saidas|saldo inicial|saldo final|rendimento liquido|movimentacoes)\b", low):
                ignored += 1
                continue
            if not start_rx.match(low):
                continue
            m = money_rx.search(line)
            if not m or current_date is None:
                continue
            desc = line[:m.start()].strip(" -:|")
            if not desc:
                continue
            token = m.group(1).replace("−", "-").replace(" ", "")
            try:
                raw_amount = parse_amount(token, decimal_hint=",")
            except AmountParseError:
                continue
            explicit = token.startswith(("-", "+")) or token.endswith(("-", "−"))
            amount = signed(desc, raw_amount, explicit)
            txs.append(ParsedTransaction(
                description=desc, date=current_date, amount_cents=amount,
                row_ref=f"página {pno}, linha {lno}", kind_hint="explicito",
                raw={"pagina": str(pno), "layout": "nubank", "linha": raw.strip()},
            ))
    full = norm("\n".join(texts))
    m = re.search(r"saldo inicial\s*(?:r\$)?\s*([\d.]+,\d{2})", full)
    if m:
        opening = parse_amount(m.group(1), decimal_hint=",")
    m = re.search(r"saldo final do periodo\s*(?:r\$)?\s*([\d.]+,\d{2})", full)
    if m:
        closing = parse_amount(m.group(1), decimal_hint=",")
    if ignored:
        warnings.append(f"Layout Nubank: {ignored} linha(s) de totais/saldos foram ignoradas.")
    return txs, opening, closing

def parse_pdf(data: bytes, *, max_pages: int, max_ocr_pages: int) -> ParseResult:
    texts, ocr_pages, warnings = extract_pages(data, max_pages=max_pages, max_ocr_pages=max_ocr_pages)
    full = "\n".join(texts)
    if not full.strip():
        raise ParseError("Não encontramos texto no PDF, nem com OCR. Tente um arquivo com melhor qualidade.")
    method = "texto do PDF"
    if ocr_pages:
        method = "OCR (Tesseract, português)" if len(ocr_pages) == len(texts) else "texto do PDF + OCR"
    res = ParseResult(format="PDF", method=method, warnings=list(warnings))
    if ocr_pages:
        res.warnings.append(
            "Parte do documento foi lida por OCR (reconhecimento de imagem). Confira datas e valores com atenção."
        )
    year, year_reliable = _year_hint(full)
    res.period_start, res.period_end = _period(full)
    year_note_added = False
    nfull = norm(full)
    res.institution = _detect_institution(full)
    m = re.search(r"conta(?:\s+corrente)?[:\s]+(\d[\d\-./]{3,20})(?![\d\-./])", nfull)
    if m:
        res.account_id = m.group(1).strip()

    if res.institution == "Nubank":
        res.transactions, res.opening_balance_cents, res.statement_balance_cents = _parse_nubank_pages(texts, res.warnings)
    if res.institution == "Asaas":
        res.transactions = _parse_asaas_pages(texts, year)
        # O extrato Asaas informa os saldos no cabeçalho, fora da tabela de movimentos.
        opening_match = re.search(r"saldo inicial(?: do periodo)?\s*(?:r\$)?\s*([\d.]+,\d{2})", nfull)
        closing_match = re.search(r"saldo final(?: do periodo)?\s*(?:r\$)?\s*([\d.]+,\d{2})", nfull)
        if opening_match:
            res.opening_balance_cents = parse_amount(opening_match.group(1), decimal_hint=",")
        if closing_match:
            res.statement_balance_cents = parse_amount(closing_match.group(1), decimal_hint=",")
    current: ParsedTransaction | None = None
    if not res.transactions:
      for pno, text in enumerate(texts, start=1):
        for lno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            # Alguns PDFs extraem a data numa linha e o resumo na seguinte.
            # Nunca anexar nem importar totais como se fossem movimentações.
            if _is_summary_line(line):
                current = None
                continue
            dm = DATE_START.match(line)
            tail = TRAILING_AMOUNTS.search(line)
            if dm and tail:
                body = line[dm.end(): tail.start()].strip()
                if SUMMARY_ROW.search(norm(body)):
                    # Saldo final/anterior é metadado do extrato, não lançamento.
                    if "saldo" in norm(body):
                        try:
                            values = [v.strip() for v in AMOUNT_RX.findall(tail.group(1)) if v.strip()]
                            if values:
                                balance_value = parse_amount(_clean_amount_token(values[-1]), decimal_hint=",")
                                if "final" in norm(body) or "atual" in norm(body):
                                    res.statement_balance_cents = balance_value
                                    res.statement_balance_date = d
                                elif res.opening_balance_cents is None:
                                    res.opening_balance_cents = balance_value
                        except (AmountParseError, UnboundLocalError):
                            pass
                    current = None
                    continue
                tokens = AMOUNT_RX.findall(tail.group(1))
                tokens = [t.strip() for t in tokens if t.strip()]
                d, inferred = parse_date(dm.group(1), default_year=year)
                if is_balance_row(body):
                    try:
                        val = parse_amount(_clean_amount_token(tokens[-1]), decimal_hint=",")
                        if not res.transactions and res.opening_balance_cents is None:
                            res.opening_balance_cents = val
                        if d and (res.statement_balance_date is None or d >= res.statement_balance_date):
                            res.statement_balance_cents, res.statement_balance_date = val, d
                    except AmountParseError:
                        pass
                    res.ignored_balance_rows += 1
                    current = None
                    continue
                tx = ParsedTransaction(description=body or "(sem descrição)", date=d, row_ref=f"página {pno}, linha {lno}")
                tx.raw = {"linha": line.strip(), "pagina": str(pno)}
                if inferred and res.period_start and res.period_end and res.period_start.year != res.period_end.year and d:
                    # Extrato atravessa a virada do ano: ajusta pelo período declarado.
                    if d < res.period_start:
                        d = d.replace(year=res.period_end.year)
                        tx.date = d
                if inferred and year_reliable:
                    if not year_note_added:
                        res.warnings.append(f"As linhas do PDF trazem só dia e mês; usamos o ano {year} do período informado no documento.")
                        year_note_added = True
                elif inferred:
                    tx.issues.append(f"O ano não aparece na linha; usamos {year}, encontrado no documento. Confira.")
                if d is None:
                    tx.issues.append("Data não identificada.")
                try:
                    tok = _clean_amount_token(tokens[0])
                    explicit = bool(re.search(r"^-|-$|\(|D$|C$", tok.replace(" ", "")))
                    tx.amount_cents = parse_amount(tok, decimal_hint=",")
                    if len(tokens) >= 2:
                        tx.balance_cents = parse_amount(_clean_amount_token(tokens[-1]), decimal_hint=",")
                    tx.kind_hint = "explicito" if explicit else None
                except AmountParseError:
                    tx.issues.append("Valor não identificado.")
                res.transactions.append(tx)
                current = tx
                continue
            # Linha de continuação da descrição (sem data e sem valor).
            if current is not None and not tail and not dm and len(line.strip()) < 80:
                low = norm(line)
                if not re.search(r"(pagina|saldo|total|extrato|agencia|ouvidoria|sac |www\.|\.com)", low):
                    current.description = f"{current.description} {line.strip()}".strip()
                continue
            # Saldo final fora do padrão de linha com data.
            sm = re.search(r"saldo\s+(?:final|atual|disponivel|em conta)[^\d\-]*(" + AMOUNT + ")", norm(line))
            if sm:
                try:
                    res.statement_balance_cents = parse_amount(_clean_amount_token(sm.group(1)), decimal_hint=",")
                except AmountParseError:
                    pass
            elif dm or tail:
                # Linha com data ou valor que não virou lançamento: não descartar silenciosamente.
                res.unparsed.append({"ref": f"página {pno}, linha {lno}", "texto": line.strip()[:300]})
            current = None

    _resolve_signs(res)
    if res.unparsed:
        res.warnings.append(
            f"{len(res.unparsed)} linha(s) com data ou valor não foram reconhecidas como lançamento. "
            "Confira a lista na revisão e inclua manualmente o que for movimentação."
        )
    if res.ignored_balance_rows:
        res.warnings.append(
            f"{res.ignored_balance_rows} linha(s) de saldo foram usadas como referência e não contam como movimentação."
        )
    if not res.transactions:
        raise ParseError(
            "Lemos o PDF, mas não encontramos linhas de movimentação (data + descrição + valor). "
            "Se possível, exporte o extrato em OFX ou CSV no app do banco."
        )
    dates = [t.date for t in res.transactions if t.date]
    if dates:
        res.period_start = res.period_start or min(dates)
        res.period_end = res.period_end or max(dates)
    return res


def _resolve_signs(res: ParseResult) -> None:
    """Prioriza a conciliação pelo saldo; depois sinais explícitos e semântica financeira."""
    prev_balance = res.opening_balance_cents
    for tx in res.transactions:
        if tx.amount_cents is None:
            prev_balance = tx.balance_cents if tx.balance_cents is not None else prev_balance
            continue
        magnitude = abs(tx.amount_cents)
        # O saldo corrente é a evidência mais forte e resolve descrições ambíguas.
        if tx.balance_cents is not None and prev_balance is not None:
            delta = tx.balance_cents - prev_balance
            if delta == magnitude:
                tx.amount_cents = magnitude
                tx.issues = [i for i in tx.issues if "entrada ou saída" not in i.lower() and "sinal" not in i.lower()]
            elif delta == -magnitude:
                tx.amount_cents = -magnitude
                tx.issues = [i for i in tx.issues if "entrada ou saída" not in i.lower() and "sinal" not in i.lower()]
            else:
                tx.issues.append("O saldo da linha não confere com o valor; o tipo foi estimado pela descrição. Confira a conciliação.")
                tx.amount_cents = _guess_sign(tx.description, magnitude, tx)
        elif tx.kind_hint != "explicito":
            tx.amount_cents = _guess_sign(tx.description, magnitude, tx)
        prev_balance = tx.balance_cents if tx.balance_cents is not None else prev_balance


def _guess_sign(desc: str, magnitude: int, tx: ParsedTransaction) -> int:
    """Interpreta expressões financeiras comuns sem confundir juros/rendimentos com débitos."""
    d = norm(desc)
    incoming = r"\b(rendimento(?:s)?|remuneracao(?: de saldo)?|juros sobre capital|credito de juros|rendimento de aplicacao|dividendo(?:s)?|provento(?:s)?|cashback|estorno|reembolso|devolucao|resgate|deposito|recebido|recebida|credito em conta|pix recebido|ted recebida)\b"
    outgoing = r"\b(compra|pagamento|pagto|debito|saque|tarifa|taxa|iof|multa|encargo|enviado|enviada|transferencia enviada|pix enviado|boleto|anuidade|aplicacao|aporte|fatura paga)\b"
    if re.search(incoming, d):
        tx.issues.append("Entrada identificada pela descrição financeira.")
        return magnitude
    if re.search(outgoing, d):
        tx.issues.append("Saída identificada pela descrição financeira.")
        return -magnitude
    if IN_WORDS.search(d) and not OUT_WORDS.search(d):
        tx.issues.append("Entrada sugerida pela descrição; sem saldo de conferência.")
        return magnitude
    if OUT_WORDS.search(d):
        tx.issues.append("Saída sugerida pela descrição; sem saldo de conferência.")
        return -magnitude
    tx.issues.append("Tipo não identificado com segurança; sinal provisório mantido para revisão.")
    return -magnitude
    tx.issues.append("Não foi possível saber se é entrada ou saída. Defina o tipo.")
    return -magnitude
