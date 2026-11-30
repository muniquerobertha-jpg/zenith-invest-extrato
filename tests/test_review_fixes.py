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
