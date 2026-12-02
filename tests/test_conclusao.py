"""Testes das correções da etapa de conclusão: passos 1-2-3, linhas não interpretadas,
reconciliação, inclusão manual, transações atômicas, migrações, investimentos e explicações."""
import io
import json
import re
import sqlite3

import pytest

from app.importers import parse_document
from conftest import confirm, csrf_of, register, upload
from fixtures_factory import CSV_BR, OFX_V1, OFX_V1_NOV, PDF_LINES, pdf_text_bytes


def doc_id_from(r):
    return int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1))


def db(app):
    from app.db import connect

    return connect(app.config["DATABASE_PATH"])


def stepper_states(html):
    """[(numero, estado)] do indicador de etapas da importação."""
    return [(int(n), s) for s, n in re.findall(r'<li class="(is-\w+)" data-step="(\d)"', html)]


# ------------------------------------------------------------------ passos 1, 2 e 3
def test_steps_numbered_1_2_3_on_public_and_empty_dashboard(client):
    home = client.get("/").get_data(as_text=True)
    assert re.findall(r'<span class="step-n" aria-hidden="true">(\d)</span>', home) == ["1", "2", "3", "4"]
    register(client)
    painel = client.get("/painel").get_data(as_text=True)
    nums = re.findall(r'<span class="step-n" aria-hidden="true">(\d)</span>', painel)
    assert nums == ["1", "2", "3"], "a tela inicial do painel mostrava 1, 1, 1"
    for i, titulo in enumerate(["Enviar extrato", "Revisar lançamentos", "Confirmar importação"], start=1):
        assert f"Passo {i}: </span>{titulo}" in painel


def test_step_numbers_do_not_depend_on_css_counter(client):
    css = client.get("/static/css/zenith.css").get_data(as_text=True)
    assert "counter-increment" not in css and "counter(" not in css


def test_import_stepper_reflects_real_state(logged):
    upload_page = logged.get("/importar").get_data(as_text=True)
    assert stepper_states(upload_page) == [(1, "is-current"), (2, "is-pending"), (3, "is-pending")]
    for n, titulo in [(1, "Enviar extrato"), (2, "Revisar lançamentos"), (3, "Confirmar importação")]:
        assert f"<strong>{n}. {titulo}</strong>" in upload_page
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    review = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert stepper_states(review) == [(1, "is-done"), (2, "is-current"), (3, "is-pending")]
    assert review.count('aria-current="step"') == 1
    confirm(logged, did)
    done = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert stepper_states(done) == [(1, "is-done"), (2, "is-done"), (3, "is-done")]
    assert 'aria-current="step"' not in done
    assert "(concluída)" in done and "Ver no painel" in done


def test_review_with_errors_still_at_step_2(logged):
    data = "Data;Descrição;Valor\n01/10/2026;COMPRA X;abc\n".encode()
    did = doc_id_from(upload(logged, "x.csv", data))
    r = confirm(logged, did)  # bloqueado: sem valor
    page = logged.get(r.headers["Location"]).get_data(as_text=True)
    assert stepper_states(page) == [(1, "is-done"), (2, "is-current"), (3, "is-pending")]


def test_upload_error_keeps_step_1(logged):
    r = upload(logged, "x.csv", b"MZ\x90\x00" + b"\x00" * 40)
    assert stepper_states(r.get_data(as_text=True))[0] == (1, "is-current")


# ------------------------------------------------------------------ linhas não interpretadas
def test_tabular_unparsed_lines_are_reported_not_dropped():
    data = ("Data;Histórico;Valor\n01/10/2026;PADARIA;-10,00\n;Lançamentos futuros sujeitos a alteração;\n"
            "02/10/2026;MERCADO;-20,00\n").encode()
    r = parse_document("a.csv", data)
    assert len(r.transactions) == 2
    assert r.unparsed == [{"ref": "linha 3", "texto": "Lançamentos futuros sujeitos a alteração"}]
    assert any("não têm data nem valor" in w for w in r.warnings)


def test_pdf_unparsed_lines_are_reported_and_shown_in_review(logged):
    linhas = PDF_LINES + ["Total de créditos            800,00", "12/10 TED SEM VALOR NESTA LINHA"]
    r = parse_document("a.pdf", pdf_text_bytes(linhas))
    textos = [u["texto"] for u in r.unparsed]
    assert "Total de créditos 800,00" in textos and "12/10 TED SEM VALOR NESTA LINHA" in textos
    did = doc_id_from(upload(logged, "a.pdf", pdf_text_bytes(linhas)))
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "Linhas que não viraram lançamento (2)" in page and "TED SEM VALOR NESTA LINHA" in page


# ------------------------------------------------------------------ reconciliação
def test_reconciliation_csv_with_opening_and_closing(logged):
    did = doc_id_from(upload(logged, "a.csv", CSV_BR.encode("cp1252")))
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "Saldos conferidos" in page
    assert "R$ 1.000,00 + (+ R$ 1.980,54) = R$ 2.980,54" in page


def test_reconciliation_pdf_and_divergence_after_wrong_edit(app, logged):
    did = doc_id_from(upload(logged, "a.pdf", pdf_text_bytes()))
    assert "Saldos conferidos" in logged.get(f"/importar/{did}").get_data(as_text=True)
    c = db(app)
    tid = c.execute("SELECT id FROM transactions WHERE document_id=? AND description_original LIKE 'TARIFA%'", (did,)).fetchone()[0]
    tok = csrf_of(logged, f"/importar/{did}")
    logged.post(f"/importar/{did}", data={"csrf_token": tok, "next": "save", f"r{tid}_present": "1",
                                           f"r{tid}_include": "1", f"r{tid}_amount": "39,90", f"r{tid}_kind": "saida"})
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "Saldos não conferem" in page and "diferença de + R$ 10,00" in page


def test_reconciliation_insufficient_is_honest(logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "Reconciliação não disponível" in page and "não informa saldo inicial" in page
    assert "Saldos conferidos" not in page


def test_reconciliation_counts_duplicates_and_is_stored_on_confirm(app, logged):
    confirm(logged, doc_id_from(upload(logged, "a.csv", CSV_BR.encode("cp1252"))))
    alterado = CSV_BR.replace("Extrato de conta corrente", "Extrato de conta corrente (2a via)")
    did = doc_id_from(upload(logged, "b.csv", alterado.encode("cp1252")))
    assert "Saldos conferidos" in logged.get(f"/importar/{did}").get_data(as_text=True), \
        "lançamentos já importados (excluídos por duplicidade) também constam do extrato"
    confirm(logged, did)
    rec = json.loads(db(app).execute("SELECT reconciliation FROM documents WHERE id=?", (did,)).fetchone()[0])
    assert rec["status"] == "conferido"
    assert "Saldos conferidos" in logged.get(f"/importar/{did}").get_data(as_text=True)


# ------------------------------------------------------------------ inclusão manual
def test_manual_row_added_marked_and_confirmed(app, logged):
    did = doc_id_from(upload(logged, "a.pdf", pdf_text_bytes(PDF_LINES + ["12/10 TED SEM VALOR NESTA LINHA"])))
    tok = csrf_of(logged, f"/importar/{did}")
    r = logged.post(f"/importar/{did}/lancamento", data={"csrf_token": tok, "date": "2026-10-12",
                                                          "description": "TED SEM VALOR NESTA LINHA", "kind": "saida",
                                                          "amount": "50,00", "category": "transferencias", "transfer": "1"})
    assert r.status_code == 302
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "incluído por você" in page
    confirm(logged, did)
    row = db(app).execute("SELECT amount_cents, origin, is_transfer, status, date FROM transactions "
                          "WHERE description_original='TED SEM VALOR NESTA LINHA'").fetchone()
    assert tuple(row) == (-5000, "manual", 1, "confirmado", "2026-10-12")


def test_manual_row_validation_and_limits(app, logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    tok = csrf_of(logged, f"/importar/{did}")
    n0 = db(app).execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    r = logged.post(f"/importar/{did}/lancamento", data={"csrf_token": tok, "date": "", "description": "",
                                                          "kind": "", "amount": "abc"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Informe a data" in html and "Informe a descrição" in html and "valor maior que zero" in html
    assert db(app).execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == n0
    confirm(logged, did)
    r = logged.post(f"/importar/{did}/lancamento", data={"csrf_token": tok, "date": "2026-10-01",
                                                          "description": "X", "kind": "saida", "amount": "1,00"})
    assert r.status_code == 400, "não se inclui lançamento em importação já confirmada"


def test_manual_row_isolation(app, client):
    a, b = app.test_client(), app.test_client()
    register(a, email="a@example.com")
    register(b, email="b@example.com")
    did = doc_id_from(upload(a, "a.ofx", OFX_V1.encode()))
    tok = csrf_of(b, "/importar")
    r = b.post(f"/importar/{did}/lancamento", data={"csrf_token": tok, "date": "2026-10-01", "description": "X",
                                                     "kind": "saida", "amount": "1,00"})
    assert r.status_code == 404


# ------------------------------------------------------------------ atomicidade
def test_confirm_is_transactional(app, logged, monkeypatch):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    from app.finance import imports as svc

    original = svc.now_iso
    chamadas = {"n": 0}

    def falha_no_meio():
        chamadas["n"] += 1
        if chamadas["n"] == 2:  # depois de atualizar os lançamentos, antes de atualizar o documento
            raise RuntimeError("falha simulada durante a confirmação")
        return original()

    monkeypatch.setattr(svc, "now_iso", falha_no_meio)
    with app.app_context():
        from flask import g

        g.db = None
        del g.db
        with pytest.raises(RuntimeError):
            svc.confirm_document(1, did)
    c = db(app)
    assert c.execute("SELECT status FROM documents WHERE id=?", (did,)).fetchone()[0] == "revisao"
    assert {r[0] for r in c.execute("SELECT status FROM transactions WHERE document_id=?", (did,))} == {"revisao"}
    assert c.execute("SELECT COUNT(*) FROM transactions WHERE document_id=?", (did,)).fetchone()[0] == 6


def test_stage_failure_leaves_no_orphan_file_or_document(app, logged, monkeypatch):
    from app.finance import imports as svc

    def quebra(*a, **k):
        raise RuntimeError("falha simulada ao gravar os lançamentos")

    monkeypatch.setattr(svc, "_stage_rows", quebra)
    tok = csrf_of(logged, "/importar")
    r = logged.post("/importar", data={"csrf_token": tok, "file": (io.BytesIO(OFX_V1.encode()), "a.ofx")},
                    content_type="multipart/form-data")
    assert r.status_code == 500 and "Nenhum dado foi alterado" in r.get_data(as_text=True)
    docs = app.config["STORAGE_DIR"]
    assert not docs.exists() or not any(docs.iterdir()), "arquivo cifrado não pode ficar órfão"
    assert db(app).execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert db(app).execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0


# ------------------------------------------------------------------ migração de banco existente
def test_migration_adds_columns_and_preserves_existing_data(tmp_path):
    from cryptography.fernet import Fernet

    from app import create_app
    from app.db import SCHEMA

    banco = tmp_path / "antigo.sqlite3"
    c = sqlite3.connect(banco)
    c.executescript(SCHEMA)  # esquema da versão publicada, sem as colunas novas
    c.execute("INSERT INTO users(id,email,name,password_hash,consent_at,consent_version,created_at) "
              "VALUES (1,'x@example.com','X','h','2026','2026-11','2026')")
    c.execute("INSERT INTO documents(id,user_id,original_name,sha256,format,size_bytes,status,created_at) "
              "VALUES (1,1,'a.ofx','abc','OFX',10,'confirmado','2026')")
    c.execute("INSERT INTO transactions(user_id,document_id,status,description_original,amount_cents,date,created_at) "
              "VALUES (1,1,'confirmado','ANTIGO',-100,'2026-10-01','2026')")
    c.commit()
    c.close()
    create_app({"TESTING": True, "SECRET_KEY": "k" * 40, "FILE_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                "DATA_DIR": tmp_path, "DATABASE_PATH": banco, "STORAGE_DIR": tmp_path / "d", "INDICATORS_ENABLED": False})
    c = sqlite3.connect(banco)
    cols = {r[1] for r in c.execute("PRAGMA table_info(documents)")}
    assert {"opening_balance_cents", "unparsed", "reconciliation"} <= cols
    assert c.execute("SELECT description_original, amount_cents, origin FROM transactions").fetchone() == ("ANTIGO", -100, "documento")
    assert c.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


# ------------------------------------------------------------------ cálculos e explicações
def test_investments_separated_from_own_transfers(logged):
    acc_a = ("Banco A;Conta 11111-1\nData;Descrição;Valor\n03/10/2026;TED ENVIADA;-500,00\n"
             "04/10/2026;APLICACAO CDB;-300,00\n05/10/2026;RESGATE CDB;100,00\n06/10/2026;MERCADO;-100,00\n"
             "07/10/2026;SALARIO;2000,00\n")
    acc_b = "Banco B;Conta 22222-2\nData;Descrição;Valor\n04/10/2026;TED RECEBIDA;500,00\n"
    confirm(logged, doc_id_from(upload(logged, "a.csv", acc_a.encode())))
    confirm(logged, doc_id_from(upload(logged, "b.csv", acc_b.encode())))
    html = logged.get("/painel").get_data(as_text=True)
    assert "R$ 300,00 aplicados" in html and "R$ 100,00 resgatados" in html
    assert "R$ 500,00 enviados" in html and "R$ 500,00 recebidos" in html
    assert "Você aplicou R$ 300,00 em investimentos e resgatou R$ 100,00" in html
    analise = logged.get("/analise").get_data(as_text=True)
    assert "Receitas por categoria" in analise and "+ R$ 200,00" in analise  # líquido investido


def test_income_by_category_and_narrative_changes(logged):
    confirm(logged, doc_id_from(upload(logged, "out.ofx", OFX_V1.encode())))
    confirm(logged, doc_id_from(upload(logged, "nov.ofx", OFX_V1_NOV.encode())))
    html = logged.get("/painel?periodo=mes").get_data(as_text=True)
    assert "a despesa que mais aumentou foi Alimentação: de R$ 120,35 para R$ 310,10" in html
    from app.finance import analytics as an

    data = [{"amount_cents": 1000, "is_transfer": 0, "category": "receitas"},
            {"amount_cents": 500, "is_transfer": 0, "category": "outros"},
            {"amount_cents": 700, "is_transfer": 1, "category": "transferencias"},
            {"amount_cents": -50, "is_transfer": 0, "category": "outros"}]
    res = an.income_by_category(data)
    assert [(r["key"], r["total"]) for r in res] == [("receitas", 1000), ("outros", 500)]


# ------------------------------------------------------------------ cabeçalhos e formatos variados
@pytest.mark.parametrize("conteudo,esperado", [
    ("Data Mov.;Histórico;Docto.;Crédito (R$);Débito (R$);Saldo (R$)\n05/10/2026;SALARIO;123;2.500,00;;3.000,00\n"
     "06/10/2026;FARMACIA;124;;45,90;2.954,10\n", [250000, -4590]),
    ("Data,Valor,Identificador,Descrição\n05/10/2026,-32.50,abc-1,Uber\n06/10/2026,1200.00,abc-2,Pix recebido\n", [-3250, 120000]),
    ('date,description,amount\n2026-10-05,"Coffee, Inc.","-1,234.56"\n2026-10-06,Refund,"15.00"\n', [-123456, 1500]),
    ("DATA;LANCAMENTO;VALOR;TIPO\n05-10-26;CONTA DE LUZ;150,00;D\n06-10-26;DEPOSITO;80,00;C\n", [-15000, 8000]),
    ("Dt;Descricao;Vlr\n05 out 2026;MERCADO;-10,00\n", [-1000]),
])
def test_varied_headers_dates_and_number_formats(conteudo, esperado):
    r = parse_document("x.csv", conteudo.encode())
    assert [t.amount_cents for t in r.transactions] == esperado
    assert all(t.date is not None and str(t.date).startswith("2026-10") for t in r.transactions)


def test_identifier_and_bank_fields_kept():
    r = parse_document("x.csv", "Data,Valor,Identificador,Descrição\n05/10/2026,-32.50,abc-1,Uber\n".encode())
    assert r.transactions[0].external_id == "abc-1"
    o = parse_document("a.ofx", OFX_V1.encode())
    assert (o.institution, o.account_id, str(o.period_start), str(o.period_end)) == ("Banco Teste", "12345-6", "2026-10-01", "2026-10-31")


@pytest.mark.parametrize("codificacao", ["cp1252", "latin-1", "utf-8", "utf-8-sig", "utf-16"])
def test_brazilian_csv_encodings_keep_accents(codificacao):
    """Antes, a detecção estatística de codificação corrompia acentos de arquivos Windows-1252
    (ex.: "Agência" virava "Agęncia") e podia impedir o reconhecimento do cabeçalho."""
    texto = CSV_BR.replace("Extrato de conta corrente", "Extrato de conta corrente (2a via) São Paulo")
    r = parse_document("b.csv", texto.encode(codificacao))
    assert len(r.transactions) == 5 and r.account_id == "55555-1"
    from app.importers.common import decode_text

    assert "Agência" in decode_text(texto.encode(codificacao))
