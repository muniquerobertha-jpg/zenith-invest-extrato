import re

from conftest import csrf_of, register


def test_register_login_logout(client):
    r = register(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/importar")
    assert client.get("/painel").status_code == 200
    tok = csrf_of(client, "/painel")
    client.post("/sair", data={"csrf_token": tok})
    r = client.get("/painel")
    assert r.status_code == 302 and "/entrar" in r.headers["Location"]
    tok = csrf_of(client)
    r = client.post("/entrar", data={"csrf_token": tok, "email": "ANA@example.com", "password": "SenhaForte123"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/painel")


def test_wrong_password_generic_message(client):
    register(client)
    client.post("/sair", data={"csrf_token": csrf_of(client, "/painel")})
    tok = csrf_of(client)
    r = client.post("/entrar", data={"csrf_token": tok, "email": "ana@example.com", "password": "errada12345"})
    assert r.status_code == 401
    assert "E-mail ou senha incorretos" in r.get_data(as_text=True)
    r2 = client.post("/entrar", data={"csrf_token": tok, "email": "naoexiste@example.com", "password": "errada12345"})
    assert "E-mail ou senha incorretos" in r2.get_data(as_text=True)


def test_password_policy_and_duplicate_email(client):
    tok = csrf_of(client, "/criar-conta")
    r = client.post("/criar-conta", data={"csrf_token": tok, "name": "Bia", "email": "bia@example.com",
                                          "password": "curta", "password2": "curta", "consent": "1"})
    assert r.status_code == 400 and "10 caracteres" in r.get_data(as_text=True)
    r = client.post("/criar-conta", data={"csrf_token": tok, "name": "Bia", "email": "bia@example.com",
                                          "password": "SenhaForte123", "password2": "SenhaForte123"})
    assert r.status_code == 400 and "política de privacidade" in r.get_data(as_text=True)
    register(client, email="bia@example.com")
    client.post("/sair", data={"csrf_token": csrf_of(client, "/painel")})
    r = register(client, email="bia@example.com")
    assert r.status_code == 400 and "Já existe uma conta" in r.get_data(as_text=True)


def test_password_hashed(app, client):
    register(client)
    with app.app_context():
        from app.db import get_db

        h = get_db().execute("SELECT password_hash FROM users").fetchone()[0]
    assert "SenhaForte123" not in h and h.startswith("scrypt:")


def test_csrf_required(client):
    r = client.post("/entrar", data={"email": "a@b.com", "password": "x"})
    assert r.status_code == 400
    register(client)
    r = client.post("/sair")
    assert r.status_code == 400


def test_brute_force_lock(client):
    register(client)
    client.post("/sair", data={"csrf_token": csrf_of(client, "/painel")})
    tok = csrf_of(client)
    codes = [client.post("/entrar", data={"csrf_token": tok, "email": "ana@example.com", "password": "x" * 12}).status_code
             for _ in range(10)]
    assert codes[-1] == 429
    # mesmo com a senha certa, segue bloqueado durante a janela
    r = client.post("/entrar", data={"csrf_token": tok, "email": "ana@example.com", "password": "SenhaForte123"})
    assert r.status_code == 429


def test_open_redirect_blocked(client):
    register(client)
    client.post("/sair", data={"csrf_token": csrf_of(client, "/painel")})
    tok = csrf_of(client)
    r = client.post("/entrar?next=https://malicioso.example/x", data={"csrf_token": tok, "email": "ana@example.com", "password": "SenhaForte123"})
    assert r.headers["Location"].endswith("/painel")


def test_protected_routes_require_login(client):
    for path in ["/painel", "/extrato", "/importar", "/analise", "/graficos", "/categorias", "/relatorios",
                 "/configuracoes", "/perfil", "/perfil/exportar-dados", "/relatorios/mensal.pdf", "/extrato/exportar.csv",
                 "/documentos/1/original", "/importar/1", "/extrato/1"]:
        r = client.get(path)
        assert r.status_code == 302 and "/entrar" in r.headers["Location"], path


def test_public_pages(client):
    for path in ["/", "/ajuda", "/privacidade", "/termos", "/indicadores", "/entrar", "/criar-conta", "/saude"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/nao-existe").status_code == 404


def test_security_headers(client):
    r = client.get("/")
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
    assert f'nonce="{nonce}"' in r.get_data(as_text=True)
    register(client)
    assert client.get("/painel").headers["Cache-Control"] == "no-store"


def test_session_cookie_flags(client):
    r = register(client)
    cookie = r.headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_password_change_invalidates_other_sessions(app):
    a, b = app.test_client(), app.test_client()
    register(a)
    tok = csrf_of(b)
    b.post("/entrar", data={"csrf_token": tok, "email": "ana@example.com", "password": "SenhaForte123"})
    assert b.get("/painel").status_code == 200
    tok = csrf_of(a, "/perfil")
    r = a.post("/perfil", data={"csrf_token": tok, "action": "password", "current": "SenhaForte123", "new": "OutraSenha456"})
    assert r.status_code == 302
    assert a.get("/painel").status_code == 200, "sessão atual continua"
    assert b.get("/painel").status_code == 302, "outra sessão deve ser encerrada"


def test_log_redaction():
    import logging

    from app.security import RedactingFilter

    rec = logging.LogRecord("zenith", logging.INFO, "", 0, "valor R$ 1.234,56 de ana@example.com", (), None)
    RedactingFilter().filter(rec)
    assert "1.234,56" not in rec.msg and "ana@example.com" not in rec.msg


def test_upload_size_limit(app, logged):
    import io

    app.config["MAX_CONTENT_LENGTH"] = 2048
    tok = csrf_of(logged, "/importar")
    r = logged.post("/importar", data={"csrf_token": tok, "file": (io.BytesIO(b"a" * 5000), "x.csv")}, content_type="multipart/form-data")
    assert r.status_code == 413
