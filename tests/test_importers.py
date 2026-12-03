import io
import zipfile

import pytest

from app.importers import ParseError, parse_document
from fixtures_factory import CSV_BR, CSV_CD, OFX_V1, OFX_V2, PDF_LINES, pdf_scanned_bytes, pdf_text_bytes, xlsx_bytes


def totals(res):
    ins = sum(t.amount_cents for t in res.transactions if t.amount_cents > 0)
    outs = -sum(t.amount_cents for t in res.transactions if t.amount_cents < 0)
    return ins, outs


def test_ofx_v1():
    r = parse_document("extrato.ofx", OFX_V1.encode())
    assert r.format == "OFX" and r.account_id == "12345-6" and r.institution == "Banco Teste"
    assert len(r.transactions) == 6
    assert totals(r) == (500000, 301515)  # 2.015,15 de consumo + 1.000,00 de aplicação
    assert r.statement_balance_cents == 298485
    assert r.transactions[0].external_id == "A001"
    assert str(r.period_start) == "2026-10-01" and str(r.period_end) == "2026-10-31"


def test_ofx_v2_xml():
    r = parse_document("x.ofx", OFX_V2.encode())
    assert totals(r) == (25000, 3250)
    assert r.transactions[0].description == "PIX RECEBIDO — FULANO DE TAL"
    assert r.statement_balance_cents == 121750


def test_csv_brazilian_ignores_balance_rows():
    r = parse_document("extrato.csv", CSV_BR.encode("cp1252"))
    assert len(r.transactions) == 5, "linhas de SALDO não podem virar movimentação"
    assert totals(r) == (335000, 136946)
    assert r.ignored_balance_rows == 2
    assert r.statement_balance_cents == 298054
    assert r.account_id == "55555-1"
    assert r.transactions[1].description == "COMPRA CARTAO DEB IFOOD *RESTAURANTE"  # original preservado


def test_csv_credit_debit_columns():
    r = parse_document("e.csv", CSV_CD.encode())
    assert totals(r) == (100000, 21550)
    assert [t.balance_cents for t in r.transactions] == [100000, 80000, 78450]


def test_csv_missing_columns():
    with pytest.raises(ParseError, match="colunas"):
        parse_document("x.csv", b"nome;idade\nana;30\n")


def test_csv_unknown_value_is_flagged_not_invented():
    data = "Data;Descrição;Valor\n01/10/2026;COMPRA X;abc\n02/10/2026;COMPRA Y;-10,00\n".encode()
    r = parse_document("x.csv", data)
    assert r.transactions[0].amount_cents is None
    assert "Valor não identificado." in r.transactions[0].issues
    assert r.transactions[1].amount_cents == -1000


def test_xlsx():
    r = parse_document("planilha.xlsx", xlsx_bytes())
    assert r.format == "XLSX"
    assert totals(r) == (250000, 39990)
    assert str(r.transactions[0].date) == "2026-10-01"


def test_pdf_text_sign_from_balance():
    r = parse_document("extrato.pdf", pdf_text_bytes())
    assert r.method == "texto do PDF"
    assert totals(r) == (80000, 42963)
    assert r.statement_balance_cents == 187037
    # sinal confirmado pelo saldo: nenhuma pendência de "entrada ou saída"
    assert not any("entrada ou saída" in i for t in r.transactions for i in t.issues)
    assert any("ano 2026" in w for w in r.warnings)


def test_pdf_scanned_uses_ocr():
    r = parse_document("digitalizado.pdf", pdf_scanned_bytes())
    assert "OCR" in r.method
    assert totals(r) == (80000, 42963)
    assert any("OCR" in w for w in r.warnings)


def test_pdf_without_sign_or_balance_is_flagged():
    lines = ["Período: 01/10/2026 a 31/10/2026", "03/10 LOJA QUALQUER 50,00"]
    r = parse_document("a.pdf", pdf_text_bytes(lines))
    tx = r.transactions[0]
    assert abs(tx.amount_cents) == 5000
    assert any("entrada ou saída" in i for i in tx.issues)


def test_pdf_year_crossing():
    lines = ["Período: 20/12/2026 a 10/01/2027", "28/12 COMPRA A 10,00-", "05/01 COMPRA B 20,00-"]
    r = parse_document("a.pdf", pdf_text_bytes(lines))
    assert [str(t.date) for t in r.transactions] == ["2026-12-28", "2027-01-05"]
    assert [t.amount_cents for t in r.transactions] == [-1000, -2000]


def test_pdf_ignores_summary_totals_and_detects_nubank():
    lines = [
        "Nubank Nu Pagamentos S.A.",
        "Período: 01/10/2026 a 31/10/2026",
        "03/10 PIX RECEBIDO FULANO 100,00",
        "04/10 COMPRA MERCADO 25,00-",
        "Total de entradas 100,00",
        "Total de saídas 25,00",
    ]
    r = parse_document("nubank.pdf", pdf_text_bytes(lines))
    assert r.institution == "Nubank"
    assert len(r.transactions) == 2
    assert totals(r) == (10000, 2500)


def test_pdf_without_transactions():
    with pytest.raises(ParseError, match="não encontramos linhas"):
        parse_document("a.pdf", pdf_text_bytes(["Olá, este PDF não é um extrato."]))


@pytest.mark.parametrize("name,data,msg", [
    ("virus.pdf", b"MZ\x90\x00" + b"\x00" * 100, "executável"),
    ("virus.csv", b"MZ\x90\x00" + b"\x00" * 100, "executável"),
    ("a.exe", b"hello", "não suportado"),
    ("vazio.csv", b"", "vazio"),
    ("pagina.csv", b"<html><script>alert(1)</script></html>", "página web"),
    ("falso.xlsx", b"isto nao e zip", "XLSX válido"),
    ("pdf.csv", b"%PDF-1.4 ...", "extensão"),
    ("antigo.csv", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 50, "formato antigo"),
    ("falso.ofx", b"Data;Valor\n", "padrão OFX"),
])
def test_invalid_documents(name, data, msg):
    with pytest.raises(ParseError, match=msg):
        parse_document(name, data)


def test_zip_that_is_not_spreadsheet():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("documento.txt", "oi")
    with pytest.raises(ParseError, match="não é uma planilha"):
        parse_document("a.xlsx", buf.getvalue())


def test_xlsx_with_macro_rejected():
    data = xlsx_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(buf, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        dst.writestr("xl/vbaProject.bin", b"\x00" * 10)
    with pytest.raises(ParseError, match="macros"):
        parse_document("a.xlsx", buf.getvalue())


def test_corrupted_pdf():
    with pytest.raises(ParseError):
        parse_document("a.pdf", b"%PDF-1.4\n" + b"lixo" * 50)


def test_row_limit():
    rows = "Data;Descrição;Valor\n" + "".join(f"01/10/2026;X;-1,00\n" for _ in range(30))
    with pytest.raises(ParseError, match="mais de 10 linhas"):
        parse_document("a.csv", rows.encode(), max_rows=10)


def test_pdf_lines_fixture_unchanged():
    assert len(PDF_LINES) == 10


def test_pdf_nubank_daily_header_synthetic():
    # Reproduz o layout do extrato: data diária separada e totais que não são lançamentos.
    lines = [
        "Nu Pagamentos S.A. Nubank",
        "Período: 01/01/2025 a 31/01/2025",
        "Saldo inicial R$ 71,18",
        "03 JAN 2025",
        "Transferência recebida de Pessoa Exemplo R$ 100,00",
        "Total de entradas R$ 100,00",
        "04 JAN 2025",
        "Pagamento de boleto Escola Exemplo R$ 25,00",
        "Total de saídas R$ 25,00",
        "Saldo final do período R$ 146,18",
    ]
    r = parse_document("nubank.pdf", pdf_text_bytes(lines))
    assert r.institution == "Nubank"
    assert len(r.transactions) == 2
    assert totals(r) == (10000, 2500)
    assert r.opening_balance_cents == 7118
    assert r.statement_balance_cents == 14618


def test_pdf_asaas_synthetic_detects_bank_and_transactions():
    lines = [
        "Asaas Gestão Financeira",
        "Extrato de movimentações",
        "Período: 14/05/2026 a 21/05/2026",
        "14/05/2026 Cobrança recebida Cliente Exemplo R$ 25,00",
        "15/05/2026 Taxa do Pix R$ 1,99-",
        "16/05/2026 Mensageria R$ 0,99-",
    ]
    r = parse_document("asaas.pdf", pdf_text_bytes(lines))
    assert r.institution == "Asaas"
    assert len(r.transactions) == 3
    assert totals(r) == (2500, 298)


def test_pdf_nubank_masked_cpf_hyphen_is_not_a_negative_sign():
    lines = [
        "Nu Pagamentos S.A. Nubank",
        "Período: 01/01/2025 a 31/01/2025",
        "08 JAN 2025",
        "Transferência recebida pelo Pix Pessoa Exemplo - •••.803.641- 1.000,00",
    ]
    r = parse_document("nubank.pdf", pdf_text_bytes(lines))
    assert len(r.transactions) == 1
    assert r.transactions[0].amount_cents == 100000


def test_pdf_asaas_extracts_opening_and_closing_balances():
    lines = [
        "Asaas Gestão Financeira",
        "Período 14 de Maio de 2026 a 21 de Maio de 2026",
        "Saldo inicial do período R$ 100,00",
        "Saldo final do período R$ 122,02",
        "Data Movimentações Valor",
        "14/05/2026 Cobrança recebida Cliente Exemplo R$ 25,00",
        "15/05/2026 Taxa do Pix R$ -1,99",
        "16/05/2026 Taxa de mensageria R$ -0,99",
    ]
    r = parse_document("asaas.pdf", pdf_text_bytes(lines))
    assert r.opening_balance_cents == 10000
    assert r.statement_balance_cents == 12202


def test_pdf_ignores_nubank_summary_when_pdf_splits_description_from_date():
    # Alguns PDFs extraem data e texto-resumo em linhas distintas.
    lines = [
        "Nubank Nu Pagamentos S.A.",
        "Período: 01/01/2025 a 31/01/2025",
        "04 JAN 2025",
        "Transferência recebida Pessoa Exemplo R$ 100,00",
        "Total de entradas",
        "R$ 100,00",
        "10 JAN 2025",
        "Compra mercado R$ 25,00-",
        "Total de saídas",
        "R$ 25,00",
    ]
    r = parse_document("nubank.pdf", pdf_text_bytes(lines))
    assert r.institution == "Nubank"
    assert len(r.transactions) == 2
    assert totals(r) == (10000, 2500)
    assert all("Total de" not in t.description for t in r.transactions)


def test_real_nubank_layout_prioritizes_issuer_over_banks_in_pix_details():
    lines = [
        "Robertha Munique Oliveira Martins Ferreira",
        "CPF •••.803.641-•• Agência 0001 Conta",
        "5418387-7",
        "01 DE JANEIRO DE 2025 a 31 DE JANEIRO DE 2025 VALORES EM R$",
        "Saldo inicial 71,18",
        "Rendimento líquido +0,00",
        "Saldo final do período R$ 46,21",
        "Total de entradas +29.724,37",
        "Total de saídas -29.749,34",
        "Movimentações",
        "04 JAN 2025 Total de saídas - 35,00",
        "Transferência enviada pelo Pix Edilene Maria Da Silva - CAIXA ECONOMICA FEDERAL (0104) 35,00",
        "07 JAN 2025 Total de saídas - 35,00",
        "Transferência enviada pelo Pix Edilene Maria Da Silva - CAIXA ECONOMICA FEDERAL (0104) 35,00",
        "08 JAN 2025 Total de entradas + 11.829,43",
        "Transferência recebida pelo Pix ROBERTHA MUNIQUE - BRB - BCO DE BRASILIA S.A. (0070) 11.829,43",
        "09 JAN 2025 Total de entradas + 1.399,00",
        "Transferência recebida pelo Pix SUZULEIDE BARROS - BCO SANTANDER (BRASIL) S.A. (0033) 1.399,00",
        "10 JAN 2025 Total de entradas + 205,50",
        "Transferência recebida pelo Pix ROBERTHA MUNIQUE - BRB (0070) 100,00",
        "Transferência recebida pelo Pix Jhoyce Hayne - MERCADO PAGO IP LTDA. (0323) 105,50",
        "Total de saídas - 13.290,95",
        "Pagamento de boleto efetuado COL IDEAL FUNDAMENTAL LTDA 1.201,74",
        "Aplicação RDB 5.000,00",
        "Transferência enviada pelo Pix MARIA EDUARDA - BRB (0070) 960,00",
        "Aplicação RDB 4.500,00",
        "Nu Financeira S.A. - Sociedade de Crédito, Financiamento e Investimento",
        "Nu Pagamentos S.A. - Instituição de Pagamento",
    ]
    r = parse_document("NU_54183877_01JAN2025_31JAN2025.pdf", pdf_text_bytes(lines))
    assert r.institution == "Nubank"
    assert r.account_id == "5418387-7"
    assert len(r.transactions) == 10
    assert all(not t.description.lower().startswith("total de") for t in r.transactions)
    assert r.transactions[0].amount_cents == -3500
    assert r.transactions[2].amount_cents == 1182943
    assert r.opening_balance_cents == 7118
    assert r.statement_balance_cents == 4621


def test_pdf_interest_and_saved_money_yield_are_incoming():
    from datetime import date
    from app.importers.common import ParseResult, ParsedTransaction
    from app.importers.pdf import _resolve_signs

    tx = ParsedTransaction(
        description="Rendimento do dinheiro guardado",
        date=date(2026, 11, 3),
        amount_cents=-352,
    )
    parsed = ParseResult(
        format="PDF",
        method="texto do PDF",
        transactions=[tx],
    )
    _resolve_signs(parsed)
    assert tx.amount_cents == 352


def test_pdf_balance_overrides_incorrect_explicit_sign():
    from datetime import date
    from app.importers.common import ParseResult, ParsedTransaction
    from app.importers.pdf import _resolve_signs

    tx = ParsedTransaction(
        description="Crédito de rendimento",
        date=date(2026, 11, 3),
        amount_cents=-352,
        balance_cents=10352,
        kind_hint="explicito",
    )
    parsed = ParseResult(
        format="PDF",
        method="texto do PDF",
        transactions=[tx],
        opening_balance_cents=10000,
    )
    _resolve_signs(parsed)
    assert tx.amount_cents == 352
    assert not any("não confere" in issue for issue in tx.issues)


def test_pdf_interest_keyword_is_not_treated_as_expense():
    from datetime import date
    from app.importers.common import ParsedTransaction
    from app.importers.pdf import _guess_sign

    tx = ParsedTransaction(description="Juros recebidos sobre saldo", date=date(2026, 11, 3))
    assert _guess_sign(tx.description, 352, tx) == 352


def test_financial_categories_distinguish_income_interest_from_charged_interest():
    from app.finance.categories import suggest

    assert suggest("Rendimento do dinheiro guardado", 352).category == "receitas"
    assert suggest("Juros recebidos sobre saldo", 352).category == "receitas"
    assert suggest("Juros de mora da fatura", -352).category == "impostos"
    assert suggest("Resgate CDB", 10000).category == "investimentos"


def test_financial_categories_identify_common_incoming_transfers():
    from app.finance.categories import suggest

    assert suggest("PIX recebido de cliente", 25000).category == "receitas"
    assert suggest("Transferência recebida", 25000).category == "receitas"
