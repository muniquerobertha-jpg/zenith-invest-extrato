"""Arquivo WSGI para o plano GRATUITO do PythonAnywhere.

Copie o conteúdo deste arquivo para o arquivo WSGI do seu web app
(aba "Web" → "WSGI configuration file") e ajuste USUARIO.

Os segredos NÃO ficam no GitHub: eles ficam em /home/USUARIO/.zenith.env,
arquivo privado (permissão 600) criado pelo comando `python deploy/criar_segredos.py`.
"""
import os
import sys

USUARIO = "SEU_USUARIO"
PROJETO = f"/home/{USUARIO}/zenith-invest"
ARQUIVO_SEGREDOS = f"/home/{USUARIO}/.zenith.env"

with open(ARQUIVO_SEGREDOS, encoding="utf-8") as fh:
    for linha in fh:
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip())

if PROJETO not in sys.path:
    sys.path.insert(0, PROJETO)

from app import create_app  # noqa: E402

application = create_app()
