"""Armazenamento privado e cifrado dos documentos enviados.

Os arquivos ficam fora de /static, com nome aleatório, cifrados com Fernet
(AES-128-CBC + HMAC-SHA256). Só são lidos por rotas autenticadas do dono.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from flask import current_app


class StorageError(RuntimeError):
    pass


def _fernet() -> Fernet:
    key = current_app.config.get("FILE_ENCRYPTION_KEY")
    if not key:
        raise StorageError("Chave de criptografia de arquivos não configurada (ZENITH_FILE_KEY).")
    raw = key.encode() if isinstance(key, str) else key
    try:
        return Fernet(raw)
    except ValueError:
        # Aceita qualquer segredo forte (ex.: gerado pela hospedagem) derivando uma chave Fernet.
        import base64
        import hashlib

        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"zenith-file-key|" + raw).digest()))


def encrypt_text(text: str) -> str:
    """Cifra texto para guardar no banco (ex.: a linha original completa do extrato)."""
    return "enc:" + _fernet().encrypt(text.encode()).decode()


def decrypt_text(value: str | None) -> str:
    if not value:
        return ""
    if not value.startswith("enc:"):
        return value  # registro antigo, sem cifra
    try:
        return _fernet().decrypt(value[4:].encode()).decode()
    except InvalidToken:
        return ""


def _dir() -> Path:
    d = Path(current_app.config["STORAGE_DIR"])
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:  # pragma: no cover
        pass
    return d


def save_encrypted(data: bytes) -> str:
    name = secrets.token_hex(20) + ".bin"
    path = _dir() / name
    token = _fernet().encrypt(data)
    with open(path, "wb") as fh:
        fh.write(token)
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover
        pass
    return name


def _safe_path(stored_name: str) -> Path:
    if not stored_name or "/" in stored_name or "\\" in stored_name or stored_name.startswith("."):
        raise StorageError("nome de arquivo inválido")
    return _dir() / stored_name


def load_decrypted(stored_name: str) -> bytes:
    path = _safe_path(stored_name)
    try:
        return _fernet().decrypt(path.read_bytes())
    except (FileNotFoundError, InvalidToken) as exc:
        raise StorageError("documento indisponível") from exc


def delete_file(stored_name: str | None) -> None:
    if not stored_name:
        return
    try:
        _safe_path(stored_name).unlink(missing_ok=True)
    except StorageError:
        pass
