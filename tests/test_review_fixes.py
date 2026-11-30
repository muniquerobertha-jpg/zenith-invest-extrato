"""Testes das correções feitas na revisão de segurança pré-publicação."""
import io
import os
import re
import stat

from conftest import confirm, csrf_of, upload
from fixtures_factory import OFX_V1


def test_database_and_data_dir_are_private(app):
    db = app.config["DATABASE_PATH"]
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(app.config["DATA_DIR"]).st_mode) == 0o700


def test_raw_row_encrypted_in_database_and_readable_in_app(app, logged):
    r = upload(logged, "a.ofx", OFX_V1.encode())
    did = int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1))
    confirm(logged, did)
    from app.db import connect

    c = connect(app.config["DATABASE_PATH"])
    tid, raw = c.execute("SELECT id, raw FROM transactions WHERE description_original='NETFLIX.COM'").fetchone()
    assert raw.startswith("enc:") and "NETFLIX" not in raw and "54.90" not in raw
    html = logged.get(f"/extrato/{tid}").get_data(as_text=True)
    assert "TRNAMT: -54.90" in html


def test_accented_filename_keeps_extension(logged):
    tok = csrf_of(logged, "/importar")
    r = logged.post("/importar", data={"csrf_token": tok, "file": (io.BytesIO(OFX_V1.encode()), "extrato_março_ção.ofx")},
                    content_type="multipart/form-data")
    assert r.status_code == 302 and "/importar/" in r.headers["Location"]


def test_ocr_time_budget(monkeypatch):
    import time

    from app.importers import pdf
    from fixtures_factory import pdf_scanned_bytes

    clock = iter([0, 0, 100, 100, 100])
    monkeypatch.setattr(time, "monotonic", lambda: next(clock, 100))
    out = pdf._ocr(pdf_scanned_bytes(), [0, 0, 0])
    assert len(out) == 1, "após estourar o orçamento, as páginas restantes não são processadas"


def test_database_not_in_wal_mode(app):
    """WAL não funciona em sistema de arquivos de rede (PythonAnywhere)."""
    from app.db import connect

    c = connect(app.config["DATABASE_PATH"])
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert not os.path.exists(str(app.config["DATABASE_PATH"]) + "-wal")


def test_existing_wal_database_is_converted_without_data_loss(tmp_path):
    """Banco criado pela versão anterior (WAL) é convertido sem apagar dados nem documentos."""
    import sqlite3

    from cryptography.fernet import Fernet

    from app import create_app
    from conftest import csrf_of, upload

    key = Fernet.generate_key().decode()
    cfg = {"TESTING": True, "SECRET_KEY": "k" * 40, "FILE_ENCRYPTION_KEY": key, "DATA_DIR": tmp_path,
           "DATABASE_PATH": tmp_path / "z.sqlite3", "STORAGE_DIR": tmp_path / "docs", "INDICATORS_ENABLED": False}
    app1 = create_app(cfg)
    c1 = app1.test_client()
    from conftest import register

    register(c1)
    r = upload(c1, "a.ofx", OFX_V1.encode())
    did = int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1))
    confirm(c1, did)
    # Simula o banco como a versão publicada deixava: em modo WAL.
    raw = sqlite3.connect(tmp_path / "z.sqlite3")
    assert raw.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    before = raw.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    stored = raw.execute("SELECT stored_name FROM documents").fetchone()[0]
    file_bytes = (tmp_path / "docs" / stored).read_bytes()
    raw.close()

    app2 = create_app(cfg)  # nova versão inicia sobre o banco existente
    c = sqlite3.connect(tmp_path / "z.sqlite3")
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == before == 6
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert (tmp_path / "docs" / stored).read_bytes() == file_bytes, "documento armazenado intacto"
    c2 = app2.test_client()
    tok = csrf_of(c2)
    c2.post("/entrar", data={"csrf_token": tok, "email": "ana@example.com", "password": "SenhaForte123"})
    assert c2.get(f"/documentos/{did}/original").data == OFX_V1.encode(), "original ainda decifra"
    from fixtures_factory import pdf_text_bytes

    r = upload(c2, "extrato.pdf", pdf_text_bytes())
    assert r.status_code == 302 and "/importar/" in r.headers["Location"], "importação de PDF após a conversão"

