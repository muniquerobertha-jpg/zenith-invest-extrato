import pytest
from cryptography.fernet import Fernet

from app import create_app


def test_production_requires_secrets(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="ZENITH_SECRET_KEY"):
        create_app({"ENV": "production", "SECRET_KEY": "", "DATA_DIR": tmp_path, "DATABASE_PATH": tmp_path / "a.db"})
    with pytest.raises(RuntimeError, match="ZENITH_FILE_KEY"):
        create_app({"ENV": "production", "SECRET_KEY": "x" * 40, "FILE_ENCRYPTION_KEY": "", "DATA_DIR": tmp_path,
                    "DATABASE_PATH": tmp_path / "a.db"})


def test_production_headers_and_cookie(tmp_path):
    app = create_app({"ENV": "production", "SECRET_KEY": "x" * 40, "FILE_ENCRYPTION_KEY": "segredo-qualquer-gerado-pela-hospedagem",
                      "SESSION_COOKIE_SECURE": True, "DATA_DIR": tmp_path, "DATABASE_PATH": tmp_path / "a.db",
                      "STORAGE_DIR": tmp_path / "d", "TESTING": True})
    c = app.test_client()
    r = c.get("/")
    assert "Strict-Transport-Security" in r.headers
    with app.app_context():
        from app.storage import load_decrypted, save_encrypted

        name = save_encrypted(b"conteudo")  # chave não-Fernet é derivada com segurança
        assert load_decrypted(name) == b"conteudo"


def test_storage_rejects_path_traversal(app):
    from app.storage import StorageError, load_decrypted

    with app.app_context():
        for bad in ("../x", "/etc/passwd", ".dev_file_key", "a\\b"):
            with pytest.raises(StorageError):
                load_decrypted(bad)


def test_fernet_key_still_supported(app):
    app.config["FILE_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    with app.app_context():
        from app.storage import load_decrypted, save_encrypted

        assert load_decrypted(save_encrypted(b"ok")) == b"ok"


def test_responsive_markup(client):
    html = client.get("/").get_data(as_text=True)
    assert 'name="viewport"' in html and "width=device-width" in html
    css = client.get("/static/css/zenith.css").get_data(as_text=True)
    for bp in ("max-width: 960px", "max-width: 720px", ".table.responsive", ".bottom-nav"):
        assert bp in css
