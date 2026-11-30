"""Gera o arquivo privado de segredos do Zenith Invest na hospedagem.

Uso (no console Bash do PythonAnywhere):  python deploy/criar_segredos.py
Cria ~/.zenith.env com permissão 600. Não sobrescreve um arquivo existente,
porque trocar a ZENITH_FILE_KEY impediria a leitura dos documentos já enviados.
"""
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

destino = Path.home() / ".zenith.env"
dados = Path.home() / "zenith-dados"

if destino.exists():
    raise SystemExit(f"{destino} já existe. Nada foi alterado.")

dados.mkdir(mode=0o700, exist_ok=True)
conteudo = f"""ZENITH_ENV=production
ZENITH_SECRET_KEY={secrets.token_urlsafe(48)}
ZENITH_FILE_KEY={Fernet.generate_key().decode()}
ZENITH_DATA_DIR={dados}
ZENITH_SECURE_COOKIES=1
ZENITH_TRUST_PROXY=1
ZENITH_MAX_UPLOAD_MB=5
ZENITH_MAX_OCR_PAGES=5
ZENITH_DOC_RETENTION_DAYS=30
ZENITH_INDICATORS_ENABLED=1
ZENITH_AI_ENABLED=0
"""
fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as fh:
    fh.write(conteudo)
print(f"Segredos criados em {destino} (permissão 600). Guarde uma cópia da ZENITH_FILE_KEY em local seguro.")
