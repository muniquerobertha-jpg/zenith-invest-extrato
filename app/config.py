"""Configuração do Zenith Invest.

Todos os segredos vêm de variáveis de ambiente. Nada sensível fica no código.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "sim", "on"}


class Config:
    ENV = os.environ.get("ZENITH_ENV", "development")
    SECRET_KEY = os.environ.get("ZENITH_SECRET_KEY", "")
    # Chave Fernet (base64 urlsafe, 32 bytes) usada para cifrar os documentos enviados.
    FILE_ENCRYPTION_KEY = os.environ.get("ZENITH_FILE_KEY", "")

    DATA_DIR = Path(os.environ.get("ZENITH_DATA_DIR", str(BASE_DIR / "instance")))
    DATABASE_PATH = Path(os.environ.get("ZENITH_DATABASE", str(DATA_DIR / "zenith.sqlite3")))
    STORAGE_DIR = Path(os.environ.get("ZENITH_STORAGE_DIR", str(DATA_DIR / "documentos")))

    MAX_UPLOAD_MB = int(os.environ.get("ZENITH_MAX_UPLOAD_MB", "10"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024 + 64 * 1024
    MAX_PDF_PAGES = int(os.environ.get("ZENITH_MAX_PDF_PAGES", "60"))
    MAX_OCR_PAGES = int(os.environ.get("ZENITH_MAX_OCR_PAGES", "15"))
    MAX_ROWS_PER_IMPORT = int(os.environ.get("ZENITH_MAX_ROWS", "20000"))

    # Retenção (LGPD): documentos originais são apagados após N dias.
    DOCUMENT_RETENTION_DAYS = int(os.environ.get("ZENITH_DOC_RETENTION_DAYS", "90"))

    SESSION_COOKIE_NAME = "zenith_sessao"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("ZENITH_SECURE_COOKIES", ENV == "production")
    PERMANENT_SESSION_LIFETIME = int(os.environ.get("ZENITH_SESSION_MINUTES", "120")) * 60
    PREFERRED_URL_SCHEME = "https" if ENV == "production" else "http"

    # Indicadores econômicos (Banco Central do Brasil, SGS).
    BCB_SGS_BASE = os.environ.get("ZENITH_BCB_SGS_BASE", "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados")
    INDICATOR_CACHE_HOURS = int(os.environ.get("ZENITH_INDICATOR_CACHE_HOURS", "6"))
    INDICATORS_ENABLED = _bool("ZENITH_INDICATORS_ENABLED", True)

    # IA generativa opcional. Desligada sem chave. A chave fica só no servidor.
    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
    AI_MODEL = os.environ.get("ZENITH_AI_MODEL", "claude-haiku-4-5")
    AI_ENABLED = _bool("ZENITH_AI_ENABLED", False) and bool(ANTHROPIC_API_KEY)

    TRUST_PROXY = _bool("ZENITH_TRUST_PROXY", ENV == "production")
    TESTING = False
