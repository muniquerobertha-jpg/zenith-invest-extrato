import json
import re

from conftest import confirm, csrf_of, register, upload
from fixtures_factory import CSV_BR, OFX_V1, OFX_V1_NOV, OFX_V2, pdf_text_bytes, xlsx_bytes


def doc_id_from(r):
    m = re.search(r"/importar/(\d+)", r.headers["Location"])
    assert m, r.headers.get("Location")
    return int(m.group(1))


def db(app):
    from app.db import connect

    return connect(app.config["DATABASE_PATH"])


def test_full_flow_ofx(app, logged):
    r = upload(logged, "outubro.ofx", OFX_V1.encode())
    assert r.status_code == 302
    did = doc_id_from(r)
    page = logged.get(f"/importar/{did}").get_data(as_text=True)
    assert "NETFLIX.COM" in page and "Tarifa mensal do pacote de serviços do banco" in page
    # Antes de confirmar, nada no painel
    assert "Seu céu financeiro ainda está vazio" in logged.get("/painel").get_data(as_text=True)
    r = confirm(logged, did)
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/importar/{did}")
    done = logged.get(r.headers["Location"]).get_data(as_text=True)
    assert "foi importado" in done and 'data-step="3"' in done
    html = logged.get("/painel?periodo=tudo").get_data(as_text=True)
    assert "R$ 5.000,00" in html            # entradas
    assert "R$ 2.015,15" in html            # saídas sem a aplicação
    assert "R$ 2.984,85" in html            # saldo informado no OFX
    assert "R$ 1.000,00 aplicados" in html   # aplicação separada, fora dos totais
    c = db(app)
    rows = c.execute("SELECT status, is_transfer, category FROM transactions").fetchall()
    assert all(r[0] == "confirmado" for r in rows)
    assert ("confirmado", 1, "investimentos") in [tuple(r) for r in rows]


def test_same_file_twice_is_blocked(logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    confirm(logged, did)
    r = upload(logged, "a-copia.ofx", OFX_V1.encode())
    assert r.status_code == 302 and "documento=" in r.headers["Location"]


def test_overlapping_statement_duplicates_excluded(app, logged):
    """Mesmo conteúdo em outro arquivo (bytes diferentes) → lançamentos marcados e excluídos."""
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    confirm(logged, did)
    altered = OFX_V1.replace("OLDFILEUID:NONE", "OLDFILEUID:OUTRO").encode()
    did2 = doc_id_from(upload(logged, "b.ofx", altered))
    c = db(app)
    rows = c.execute("SELECT include, duplicate_of, issues FROM transactions WHERE document_id=?", (did2,)).fetchall()
    assert len(rows) == 6 and all(r[0] == 0 and r[1] for r in rows)
    assert "já foi importado" in rows[0][2]
    confirm(logged, did2)
    assert c.execute("SELECT COUNT(*) FROM transactions WHERE status='confirmado'").fetchone()[0] == 6


def test_review_edits_and_blockers(app, logged):
    data = "Data;Descrição;Valor\n01/10/2026;COMPRA X;abc\n02/10/2026;PADARIA;-10,00\n".encode()
    did = doc_id_from(upload(logged, "x.csv", data))
    r = confirm(logged, did)
    assert "/importar/" in r.headers["Location"], "confirmação bloqueada por valor ausente"
    c = db(app)
    t1, t2 = [r[0] for r in c.execute("SELECT id FROM transactions WHERE document_id=? ORDER BY id", (did,))]
    tok = csrf_of(logged, f"/importar/{did}")
    form = {"csrf_token": tok, "next": "confirm",
            f"r{t1}_present": "1", f"r{t1}_include": "1", f"r{t1}_amount": "25,50", f"r{t1}_kind": "saida", f"r{t1}_category": "compras",
            f"r{t2}_present": "1", f"r{t2}_include": "1", f"r{t2}_kind": "saida", f"r{t2}_category": "alimentacao"}
    r = logged.post(f"/importar/{did}", data=form)
    assert r.headers["Location"].endswith(f"/importar/{did}"), "confirmação concluída leva à etapa final"
    row = c.execute("SELECT amount_cents, category, category_source, issues, description_original FROM transactions WHERE id=?", (t1,)).fetchone()
    assert row[0] == -2550 and row[1] == "compras" and row[2] == "usuario"
    assert "ajustado por você" in row[3]
    assert row[4] == "COMPRA X", "descrição original preservada"


def test_excluded_rows_are_dropped(app, logged):
    did = doc_id_from(upload(logged, "x.csv", CSV_BR.encode("cp1252")))
    c = db(app)
    ids = [r[0] for r in c.execute("SELECT id FROM transactions WHERE document_id=? ORDER BY id", (did,))]
    tok = csrf_of(logged, f"/importar/{did}")
    form = {"csrf_token": tok, "next": "confirm"}
    for i in ids:
        form[f"r{i}_present"] = "1"
        if i != ids[0]:
            form[f"r{i}_include"] = "1"
    logged.post(f"/importar/{did}", data=form)
    assert c.execute("SELECT COUNT(*) FROM transactions WHERE status='confirmado'").fetchone()[0] == 4


def test_all_formats_through_web(logged):
    for name, data in [("a.ofx", OFX_V2.encode()), ("b.csv", CSV_BR.encode()), ("c.xlsx", xlsx_bytes()), ("d.pdf", pdf_text_bytes())]:
        r = upload(logged, name, data)
        assert r.status_code == 302, name
        assert confirm(logged, doc_id_from(r)).status_code == 302


def test_invalid_upload_message(logged):
    r = upload(logged, "x.csv", b"MZ\x90\x00" + b"\x00" * 40)
    assert r.status_code == 400
    assert "recusado por segurança" in r.get_data(as_text=True)


def test_file_is_encrypted_at_rest(app, logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    c = db(app)
    name = c.execute("SELECT stored_name FROM documents WHERE id=?", (did,)).fetchone()[0]
    raw = (app.config["STORAGE_DIR"] / name).read_bytes()
    assert b"NETFLIX" not in raw and b"OFX" not in raw
    r = logged.get(f"/documentos/{did}/original")  # o dono baixa o original decifrado
    assert r.status_code == 200 and r.data == OFX_V1.encode()


def test_discard_removes_file(app, logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    c = db(app)
    name = c.execute("SELECT stored_name FROM documents WHERE id=?", (did,)).fetchone()[0]
    tok = csrf_of(logged, "/importar")
    logged.post(f"/importar/{did}/excluir", data={"csrf_token": tok})
    assert not (app.config["STORAGE_DIR"] / name).exists()
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_two_months_recurring_and_comparison(logged):
    confirm(logged, doc_id_from(upload(logged, "out.ofx", OFX_V1.encode())))
    confirm(logged, doc_id_from(upload(logged, "nov.ofx", OFX_V1_NOV.encode())))
    html = logged.get("/painel?periodo=mes").get_data(as_text=True)
    assert "novembro de 2026" in html
    assert "R$ 2.204,90" in html            # saídas de novembro
    assert "R$ 5.779,95" in html            # saldo mais recente (OFX de novembro)
    assert "Netflix.com" in html or "NETFLIX" in html.upper()
    analysis = logged.get("/analise").get_data(as_text=True)
    assert "Gastos recorrentes" in analysis and "2</td>" in analysis
    charts = logged.get("/graficos?mes_a=2026-11&mes_b=2026-10").get_data(as_text=True)
    assert "comp-bars" in charts


def test_transfer_between_own_accounts(app, logged):
    a = ("Data;Descrição;Valor\nAgência 1 Conta 11111-1\n").encode()
    acc_a = "Banco A;Conta 11111-1\nData;Descrição;Valor\n03/10/2026;TED ENVIADA;-500,00\n04/10/2026;MERCADO;-100,00\n"
    acc_b = "Banco B;Conta 22222-2\nData;Descrição;Valor\n04/10/2026;TED RECEBIDA;500,00\n"
    confirm(logged, doc_id_from(upload(logged, "a.csv", acc_a.encode())))
    confirm(logged, doc_id_from(upload(logged, "b.csv", acc_b.encode())))
    c = db(app)
    rows = c.execute("SELECT description_original, is_transfer FROM transactions ORDER BY id").fetchall()
    flags = {r[0]: r[1] for r in rows}
    assert flags["TED ENVIADA"] == 1 and flags["TED RECEBIDA"] == 1 and flags["MERCADO"] == 0
    html = logged.get("/painel").get_data(as_text=True)
    assert "R$ 100,00" in html  # saídas: só o mercado
    assert a  # noqa


def test_own_name_pix_suggested_as_transfer(app, client):
    register(client, name="Ana Souza")
    data = "Data;Descrição;Valor\n03/10/2026;PIX ENVIADO ANA MARIA SOUZA;-300,00\n".encode()
    did = doc_id_from(upload(client, "a.csv", data))
    c = db(app)
    row = c.execute("SELECT is_transfer, transfer_reason FROM transactions WHERE document_id=?", (did,)).fetchone()
    assert row[0] == 1 and "seu nome" in row[1]


def test_category_rule_from_correction(app, logged):
    confirm(logged, doc_id_from(upload(logged, "out.ofx", OFX_V1.encode())))
    c = db(app)
    tid = c.execute("SELECT id FROM transactions WHERE description_original LIKE 'COMPRA CARTAO%'").fetchone()[0]
    tok = csrf_of(logged, f"/extrato/{tid}")
    logged.post(f"/extrato/{tid}", data={"csrf_token": tok, "action": "update", "category": "compras", "make_rule": "1"})
    rule = c.execute("SELECT pattern, category FROM category_rules").fetchone()
    assert rule[1] == "compras" and "supermercado exemplo" in rule[0]
    # O próximo extrato já vem com a regra aplicada
    did = doc_id_from(upload(logged, "nov.ofx", OFX_V1_NOV.encode()))
    row = c.execute("SELECT category, category_source FROM transactions WHERE document_id=? AND description_original LIKE 'COMPRA CARTAO%'", (did,)).fetchone()
    assert tuple(row) == ("compras", "regra")


def test_statement_filters_search_sort_export(logged):
    confirm(logged, doc_id_from(upload(logged, "out.ofx", OFX_V1.encode())))
    html = logged.get("/extrato?q=netflix").get_data(as_text=True)
    assert "NETFLIX.COM" in html and "ALUGUEL" not in html
    html = logged.get("/extrato?tipo=entrada").get_data(as_text=True)
    assert "SALARIO" in html and "NETFLIX" not in html
    html = logged.get("/extrato?tipo=transferencia").get_data(as_text=True)
    assert "APLICACAO" in html
    html = logged.get("/extrato?ordenar=valor_desc").get_data(as_text=True)
    assert html.index("SALARIO") < html.index("NETFLIX")
    csv_ = logged.get("/extrato/exportar.csv?categoria=assinaturas").get_data(as_text=True)
    assert "NETFLIX.COM" in csv_ and "ALUGUEL" not in csv_ and "-54,90" in csv_
    html = logged.get("/extrato?periodo=personalizado&inicio=2026-10-01&fim=2026-10-07").get_data(as_text=True)
    assert "ALUGUEL" in html and "NETFLIX" not in html


def test_user_isolation(app):
    a, b = app.test_client(), app.test_client()
    register(a, email="a@example.com")
    register(b, email="b@example.com", name="Bruno Lima")
    did = doc_id_from(upload(a, "a.ofx", OFX_V1.encode()))
    confirm(a, did)
    c = db(app)
    tid = c.execute("SELECT id FROM transactions LIMIT 1").fetchone()[0]
    assert b.get(f"/importar/{did}").status_code == 404
    assert b.get(f"/documentos/{did}/original").status_code == 404
    assert b.get(f"/extrato/{tid}").status_code == 404
    tok = csrf_of(b, "/importar")
    assert b.post(f"/importar/{did}/excluir", data={"csrf_token": tok}).status_code == 404
    assert b.post(f"/extrato/{tid}", data={"csrf_token": tok, "action": "delete"}).status_code == 404
    assert "NETFLIX" not in b.get("/extrato").get_data(as_text=True)
    assert "NETFLIX" not in b.get("/extrato/exportar.csv").get_data(as_text=True)
    assert "vazio" in b.get("/painel").get_data(as_text=True)
    # O mesmo arquivo pode ser importado por outra pessoa (duplicidade é por usuário)
    assert upload(b, "a.ofx", OFX_V1.encode()).status_code == 302
    assert c.execute("SELECT COUNT(*) FROM transactions WHERE id=?", (tid,)).fetchone()[0] == 1


def test_lgpd_export_and_delete_account(app, logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    confirm(logged, did)
    import io
    import zipfile

    r = logged.get("/perfil/exportar-dados")
    z = zipfile.ZipFile(io.BytesIO(r.data))
    data = json.loads(z.read("meus-dados-zenith.json"))
    assert len(data["lancamentos"]) == 6 and data["usuario"]["email"] == "ana@example.com"
    c = db(app)
    name = c.execute("SELECT stored_name FROM documents").fetchone()[0]
    tok = csrf_of(logged, "/perfil")
    r = logged.post("/perfil", data={"csrf_token": tok, "action": "delete_account", "confirm": "EXCLUIR", "password": "SenhaForte123"})
    assert r.status_code == 302
    for table in ("users", "documents", "transactions", "accounts", "audit_log"):
        assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert not (app.config["STORAGE_DIR"] / name).exists()


def test_retention_purge(app, logged):
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    confirm(logged, did)
    c = db(app)
    c.execute("UPDATE documents SET created_at='2020-01-01T00:00:00+00:00'")
    c.commit()
    with app.app_context():
        from app.finance.imports import purge_expired_files
        from app.storage import delete_file

        assert purge_expired_files(90, delete_file) == 1
    assert c.execute("SELECT stored_name FROM documents").fetchone()[0] is None
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 6, "dados extraídos permanecem"


def test_retention_zero_deletes_on_confirm(app, logged):
    tok = csrf_of(logged, "/configuracoes")
    logged.post("/configuracoes", data={"csrf_token": tok, "action": "prefs", "retention": "0"})
    did = doc_id_from(upload(logged, "a.ofx", OFX_V1.encode()))
    confirm(logged, did)
    assert db(app).execute("SELECT stored_name FROM documents").fetchone()[0] is None
