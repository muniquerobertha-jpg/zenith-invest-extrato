import re

import pytest
from cryptography.fernet import Fernet

from app import create_app


@pytest.fixture()
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "teste-" + "x" * 40,
        "FILE_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "DATA_DIR": tmp_path,
        "DATABASE_PATH": tmp_path / "t.sqlite3",
        "STORAGE_DIR": tmp_path / "docs",
        "INDICATORS_ENABLED": False,
    })
    yield app


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_of(client, path="/entrar"):
    html = client.get(path).get_data(as_text=True)
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "token CSRF não encontrado"
    return m.group(1)


def register(client, email="ana@example.com", name="Ana Souza", password="SenhaForte123"):
    tok = csrf_of(client, "/criar-conta")
    return client.post("/criar-conta", data={
        "csrf_token": tok, "name": name, "email": email, "password": password, "password2": password, "consent": "1",
    })


def upload(client, filename, data, account_id=""):
    import io

    tok = csrf_of(client, "/importar")
    return client.post("/importar", data={"csrf_token": tok, "account_id": account_id,
                                          "file": (io.BytesIO(data), filename)}, content_type="multipart/form-data")


def confirm(client, doc_id):
    tok = csrf_of(client, f"/importar/{doc_id}")
    return client.post(f"/importar/{doc_id}/confirmar", data={"csrf_token": tok})


@pytest.fixture()
def logged(client):
    r = register(client)
    assert r.status_code == 302
    return client
