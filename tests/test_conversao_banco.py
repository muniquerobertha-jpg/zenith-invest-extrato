"""Testes do script deploy/converter_banco.py: diagnóstico, backup, conversão, restauração
e FALHAS DURANTE o processo (processo morto à força, disco cheio, banco em uso)."""
import hashlib
import importlib.util
import os
import random
import re
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from conftest import confirm, register, upload
from fixtures_factory import OFX_V1, pdf_text_bytes

RAIZ = Path(__file__).resolve().parent.parent
SCRIPT = RAIZ / "deploy" / "converter_banco.py"


def carregar_script():
    spec = importlib.util.spec_from_file_location("converter_banco", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def dump(banco: Path) -> list[str]:
    """Conteúdo lógico completo do banco (esquema + todos os registros), lido de uma cópia."""
    import shutil
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    for suf in ("", "-wal"):
        if Path(str(banco) + suf).exists():
            shutil.copy2(str(banco) + suf, tmp / ("d.sqlite3" + suf))
    c = sqlite3.connect(tmp / "d.sqlite3")
    try:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return list(c.iterdump())
    finally:
        c.close()
        shutil.rmtree(tmp)


def hashes(pasta: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(pasta.iterdir())}


def preparar(tmp_path, linhas_extras=0):
    """Pasta de dados como a de produção: 6 lançamentos, 1 documento cifrado, banco em WAL e
    transações que existem SÓ no arquivo -wal (processo encerrado sem checkpoint)."""
    from app import create_app

    dados = tmp_path / "zenith-dados"
    cfg = {"TESTING": True, "SECRET_KEY": "k" * 40, "FILE_ENCRYPTION_KEY": Fernet.generate_key().decode(),
           "DATA_DIR": dados, "DATABASE_PATH": dados / "zenith.sqlite3", "STORAGE_DIR": dados / "documentos",
           "INDICATORS_ENABLED": False}
    c = create_app(cfg).test_client()
    register(c)
    r = upload(c, "a.ofx", OFX_V1.encode())
    confirm(c, int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1)))
    banco = dados / "zenith.sqlite3"
    filho = textwrap.dedent(f"""
        import sqlite3, os
        c = sqlite3.connect({str(banco)!r})
        c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute("INSERT INTO audit_log(user_id, action, at) VALUES (1, 'so_no_wal', '2026-11-30')")
        c.executemany("INSERT INTO audit_log(user_id, action, at) VALUES (1, ?, '2026-11-30')",
                      [('carga-' + 'x' * 200,) for _ in range({linhas_extras})])
        c.commit()
        os._exit(0)  # sem fechar: as transações ficam só no -wal
    """)
    subprocess.run([sys.executable, "-c", filho], check=True)
    assert (dados / "zenith.sqlite3-wal").stat().st_size > 0
    return cfg, dados, banco


def rodar(dados, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--dados", str(dados), *extra], capture_output=True, text=True)


# ------------------------------------------------------------------ cenários normais
def test_diagnostico_nao_altera_nenhum_byte(tmp_path):
    _, dados, banco = preparar(tmp_path)
    antes = {p.name: p.read_bytes() for p in dados.iterdir() if p.is_file()}
    r = rodar(dados)
    assert r.returncode == 0 and "Somente diagnóstico" in r.stdout and "'transactions': 6" in r.stdout
    assert {p.name: p.read_bytes() for p in dados.iterdir() if p.is_file()} == antes
    assert not list(tmp_path.glob("zenith-backup-*"))


def test_recusa_com_web_app_ativo_e_nada_muda(tmp_path):
    _, dados, banco = preparar(tmp_path)
    esperado = dump(banco)
    aberta = sqlite3.connect(banco)
    aberta.execute("SELECT COUNT(*) FROM users").fetchone()  # simula o web app com conexão aberta
    r = rodar(dados, "--executar")
    assert r.returncode == 1 and "acesso exclusivo" in r.stdout and "Nada foi alterado" in r.stdout
    assert aberta.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    aberta.close()
    assert dump(banco) == esperado


def test_conversao_completa_preserva_tudo(tmp_path):
    cfg, dados, banco = preparar(tmp_path)
    esperado = dump(banco)
    docs = hashes(dados / "documentos")
    r = rodar(dados, "--executar")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Concluído" in r.stdout
    assert dump(banco) == esperado, "conteúdo lógico idêntico, inclusive o que estava só no -wal"
    c = sqlite3.connect(banco)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 6
    assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action='so_no_wal'").fetchone()[0] == 1
    c.close()
    assert hashes(dados / "documentos") == docs
    (backup,) = tmp_path.glob("zenith-backup-*")
    snap = sqlite3.connect(backup / "zenith-snapshot.sqlite3")
    assert snap.execute("PRAGMA journal_mode").fetchone()[0] == "delete", "cópia de restauração sem WAL"
    snap.close()
    assert dump(backup / "zenith-snapshot.sqlite3") == esperado
    assert hashes(backup / "documentos") == docs
    from app import create_app

    app = create_app(cfg)
    cli = app.test_client()
    from conftest import csrf_of

    cli.post("/entrar", data={"csrf_token": csrf_of(cli), "email": "ana@example.com", "password": "SenhaForte123"})
    assert cli.get("/documentos/1/original").data == OFX_V1.encode(), "documento cifrado continua legível"
    r = upload(cli, "extrato.pdf", pdf_text_bytes())
    assert r.status_code == 302 and "/importar/" in r.headers["Location"], "importação de PDF funcionando"


# ------------------------------------------------------------------ restauração sem WAL
def test_restauracao_nao_reintroduz_wal_e_guarda_o_atual(tmp_path):
    _, dados, banco = preparar(tmp_path)
    esperado = dump(banco)
    assert rodar(dados, "--executar").returncode == 0
    (backup,) = tmp_path.glob("zenith-backup-*")
    # Simula um problema depois da conversão: uma alteração indevida no banco.
    c = sqlite3.connect(banco)
    c.execute("DELETE FROM transactions WHERE id = 1")
    c.commit()
    c.close()
    r = rodar(dados, "--restaurar", str(backup))
    assert r.returncode == 0, r.stdout + r.stderr
    assert dump(banco) == esperado
    c = sqlite3.connect(banco)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    c.close()
    (guarda,) = dados.glob("antes-da-restauracao-*")
    assert (guarda / "zenith.sqlite3").exists(), "o banco que estava em uso foi guardado, não apagado"


def test_restauracao_recusa_com_web_app_ativo(tmp_path):
    _, dados, banco = preparar(tmp_path)
    assert rodar(dados, "--executar").returncode == 0
    (backup,) = tmp_path.glob("zenith-backup-*")
    esperado = dump(banco)
    # Requisição do site em andamento (transação aberta) durante a tentativa de restauração.
    aberta = sqlite3.connect(banco, isolation_level=None)
    aberta.execute("BEGIN")
    aberta.execute("SELECT COUNT(*) FROM users").fetchone()
    r = rodar(dados, "--restaurar", str(backup))
    aberta.close()
    assert r.returncode == 1 and "acesso exclusivo" in r.stdout
    assert dump(banco) == esperado and not list(dados.glob("antes-da-restauracao-*"))


# ------------------------------------------------------------------ falhas DURANTE o processo
def test_disco_cheio_durante_o_backup_nao_converte(tmp_path, monkeypatch, capsys):
    _, dados, banco = preparar(tmp_path)
    esperado = dump(banco)
    mod = carregar_script()

    def falha_copia(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mod.shutil, "copytree", falha_copia)
    with pytest.raises(OSError):
        mod.main(["--dados", str(dados), "--executar"])
    assert dump(banco) == esperado
    c = sqlite3.connect(banco)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal", "sem backup completo, não converte"
    c.close()


def test_falha_na_copia_de_restauracao_nao_converte(tmp_path, monkeypatch, capsys):
    _, dados, banco = preparar(tmp_path)
    esperado = dump(banco)
    mod = carregar_script()
    original = mod.contagens
    chamadas = {"n": 0}

    def contagens_com_defeito(conn):
        chamadas["n"] += 1
        res = original(conn)
        if chamadas["n"] == 3:  # 1=diagnóstico, 2=reconferência sob bloqueio, 3=cópia de restauração
            res = {**res, "transactions": res.get("transactions", 0) - 1}
        return res

    monkeypatch.setattr(mod, "contagens", contagens_com_defeito)
    assert mod.main(["--dados", str(dados), "--executar"]) == 1
    assert "NÃO foi feita" in capsys.readouterr().out
    assert dump(banco) == esperado


def _matar_durante(cmd_filho: str, banco: Path, esperado: list, rodadas: int, janela: float):
    """Inicia o filho, espera um tempo aleatório dentro da janela e mata com SIGKILL.
    Depois de cada morte, o banco precisa estar íntegro e com o MESMO conteúdo lógico."""
    rng = random.Random(42)
    modos = {"wal": 0, "delete": 0}
    for _ in range(rodadas):
        p = subprocess.Popen([sys.executable, "-c", cmd_filho], stdout=subprocess.PIPE, text=True)
        assert p.stdout.readline().strip() == "pronto"
        time.sleep(rng.uniform(0, janela))
        p.send_signal(signal.SIGKILL)
        p.wait()
        assert dump(banco) == esperado, "conteúdo preservado após morte do processo"
        c = sqlite3.connect(banco)
        try:
            modo = c.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            c.close()
        assert modo in modos
        modos[modo] += 1
        if modo == "delete":  # já converteu: volta a WAL para continuar provocando falhas
            c = sqlite3.connect(banco)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA wal_autocheckpoint=0")
            c.execute("INSERT INTO audit_log(user_id, action, at) VALUES (1, 'reabastece-wal', 'x')")
            c.commit()
            esperado[:] = dump(banco)
            c.close()
    return modos


def test_processo_morto_durante_a_conversao(tmp_path):
    """SIGKILL em instantes aleatórios enquanto o SQLite executa PRAGMA journal_mode=DELETE
    (fase em que o conteúdo do -wal é transferido para o banco)."""
    _, dados, banco = preparar(tmp_path, linhas_extras=60000)
    esperado = dump(banco)
    filho = textwrap.dedent(f"""
        import sqlite3, sys
        c = sqlite3.connect({str(banco)!r}, timeout=5, isolation_level=None)
        c.execute("PRAGMA locking_mode=EXCLUSIVE"); c.execute("BEGIN EXCLUSIVE"); c.execute("COMMIT")
        print("pronto", flush=True)
        c.execute("PRAGMA journal_mode=DELETE")
        c.close()
    """)
    inicio = time.time()
    p = subprocess.Popen([sys.executable, "-c", filho], stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    p.wait()
    duracao = time.time() - inicio
    # restaura o estado WAL para os ciclos de falha
    c = sqlite3.connect(banco)
    c.execute("PRAGMA journal_mode=WAL")
    c.close()
    esperado = dump(banco)
    modos = _matar_durante(filho, banco, esperado, rodadas=25, janela=max(duracao, 0.05))
    assert sum(modos.values()) == 25


def test_processo_morto_durante_o_script_inteiro(tmp_path):
    """SIGKILL em instantes aleatórios durante o script completo (diagnóstico, backup e conversão)."""
    _, dados, banco = preparar(tmp_path, linhas_extras=20000)
    esperado = dump(banco)
    docs = hashes(dados / "documentos")
    filho = textwrap.dedent(f"""
        import runpy, sys
        print("pronto", flush=True)
        sys.argv = ["converter_banco.py", "--dados", {str(dados)!r}, "--executar"]
        runpy.run_path({str(SCRIPT)!r}, run_name="__main__")
    """)
    t0 = time.time()
    subprocess.run([sys.executable, str(SCRIPT), "--dados", str(dados)], capture_output=True)
    janela = max((time.time() - t0) * 3, 0.3)
    rng = random.Random(7)
    for _ in range(15):
        p = subprocess.Popen([sys.executable, "-c", filho], stdout=subprocess.PIPE, text=True)
        p.stdout.readline()
        time.sleep(rng.uniform(0, janela))
        p.send_signal(signal.SIGKILL)
        p.wait()
        assert dump(banco) == esperado
        assert hashes(dados / "documentos") == docs
    # Depois das falhas, uma execução completa termina normalmente e preserva tudo.
    r = rodar(dados, "--executar")
    if "já está fora do modo WAL" not in r.stdout:
        assert r.returncode == 0, r.stdout + r.stderr
    assert dump(banco) == esperado and hashes(dados / "documentos") == docs
    c = sqlite3.connect(banco)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    c.close()
