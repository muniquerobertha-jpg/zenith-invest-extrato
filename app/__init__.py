"""Zenith Invest — aplicação web para entender extratos financeiros."""
from __future__ import annotations

import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, g, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from . import db as dbmod
from .config import Config
from .security import RedactingFilter, apply_security_headers, check_csrf, csrf_token, load_current_user


def _configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(RedactingFilter())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log = logging.getLogger("zenith")
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False
    # O log de acesso do Werkzeug registra apenas método, caminho e status.
    logging.getLogger("werkzeug").addFilter(RedactingFilter())


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    if not app.config.get("SECRET_KEY"):
        if app.config["ENV"] == "production":
            raise RuntimeError("ZENITH_SECRET_KEY precisa estar definida em produção.")
        app.config["SECRET_KEY"] = _dev_secret(app, "secret_key")
    if not app.config.get("FILE_ENCRYPTION_KEY"):
        if app.config["ENV"] == "production":
            raise RuntimeError("ZENITH_FILE_KEY precisa estar definida em produção.")
        app.config["FILE_ENCRYPTION_KEY"] = _dev_secret(app, "file_key", fernet=True)

    app.permanent_session_lifetime = timedelta(seconds=app.config["PERMANENT_SESSION_LIFETIME"])
    if app.config.get("TRUST_PROXY"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    Path(app.config["DATA_DIR"]).mkdir(parents=True, exist_ok=True)
    os.umask(0o077)  # arquivos novos (banco, documentos) ficam privados ao processo
    try:
        os.chmod(app.config["DATA_DIR"], 0o700)
    except OSError:
        pass
    dbmod.init_db(app.config["DATABASE_PATH"])
    _configure_logging()

    from .filters import register_filters

    register_filters(app)

    state = {"last_purge": 0.0}

    @app.before_request
    def _before():
        g.csp_nonce = secrets.token_urlsafe(16)
        _maybe_purge(app, state)
        load_current_user()
        check_csrf()

    app.after_request(apply_security_headers)
    app.teardown_appcontext(dbmod.close_db)

    @app.context_processor
    def _ctx():
        return {"csrf_token": csrf_token, "csp_nonce": g.get("csp_nonce", ""), "current_user": g.get("user"),
                "ai_enabled": app.config.get("AI_ENABLED"), "max_upload_mb": app.config["MAX_UPLOAD_MB"]}

    from .routes import analysis, app_pages, auth, imports, indicators, public, reports, transactions

    for bp in (public.bp, auth.bp, app_pages.bp, imports.bp, transactions.bp, analysis.bp, indicators.bp, reports.bp):
        app.register_blueprint(bp)

    @app.errorhandler(HTTPException)
    def _http_error(err: HTTPException):
        if request.path.startswith("/api/"):
            return {"erro": err.description or err.name}, err.code
        messages = {
            400: ("Não foi possível concluir", err.description or "A solicitação está incompleta ou inválida."),
            401: ("Entre para continuar", "Esta área é protegida. Faça login para acessar seus dados."),
            403: ("Acesso não permitido", "Você não tem permissão para ver este conteúdo."),
            404: ("Página não encontrada", "O endereço pode ter mudado ou o conteúdo não existe mais."),
            413: ("Arquivo grande demais", f"O limite de envio é {app.config['MAX_UPLOAD_MB']} MB por arquivo."),
            429: ("Muitas tentativas", "Aguarde alguns minutos e tente novamente."),
        }
        title, text = messages.get(err.code, ("Algo deu errado", err.description or "Tente novamente."))
        return render_template("errors/error.html", code=err.code, title=title, text=text), err.code

    @app.errorhandler(Exception)
    def _unhandled(err: Exception):  # pragma: no cover - rede de segurança
        logging.getLogger("zenith").exception("Erro inesperado em %s", request.path)
        return render_template("errors/error.html", code=500, title="Algo deu errado",
                               text="Tivemos um problema inesperado. Nenhum dado foi alterado. Tente novamente."), 500

    @app.cli.command("purge")
    def purge_cmd():
        """Apaga arquivos originais fora do prazo de retenção."""
        from .finance.imports import purge_expired_files
        from .storage import delete_file

        n = purge_expired_files(app.config["DOCUMENT_RETENTION_DAYS"], delete_file)
        print(f"{n} arquivo(s) original(is) apagado(s).")

    return app


def _maybe_purge(app: Flask, state: dict) -> None:
    """Aplica a política de retenção no máximo a cada 6 horas, sem depender de agendador externo."""
    import time

    if app.config.get("TESTING") or time.time() - state["last_purge"] < 6 * 3600:
        return
    state["last_purge"] = time.time()
    try:
        from .finance.imports import purge_expired_files
        from .storage import delete_file

        purge_expired_files(app.config["DOCUMENT_RETENTION_DAYS"], delete_file)
    except Exception:  # pragma: no cover - nunca derruba a requisição
        logging.getLogger("zenith").warning("Falha ao aplicar a retenção de documentos.")


def _dev_secret(app: Flask, name: str, fernet: bool = False) -> str:
    """Gera e guarda um segredo local só para desenvolvimento (fora do Git)."""
    path = Path(app.config["DATA_DIR"]) / f".dev_{name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_text().strip()
    if fernet:
        from cryptography.fernet import Fernet

        val = Fernet.generate_key().decode()
    else:
        val = secrets.token_urlsafe(48)
    path.write_text(val)
    os.chmod(path, 0o600)
    return val
