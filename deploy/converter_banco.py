"""Converte o banco do Zenith Invest do modo WAL para o modo padrão (DELETE), com segurança,
e permite restaurar um backup SEM reintroduzir o modo WAL.

Uso, no console Bash do PythonAnywhere, COM O WEB APP DESATIVADO (aba Web → Disable):

    python deploy/converter_banco.py                          # diagnóstico: não altera nada
    python deploy/converter_banco.py --executar               # backup + conversão + conferência
    python deploy/converter_banco.py --restaurar ~/zenith-backup-AAAAMMDD-HHMMSS

Garantias:
- Nunca apaga o banco nem os documentos. Na restauração, os arquivos atuais são movidos para
  uma pasta "antes-da-restauracao-..." dentro da pasta de dados, e não apagados.
- O diagnóstico lê uma cópia; o arquivo original não é aberto.
- Backup e conversão acontecem sob BLOQUEIO EXCLUSIVO do SQLite: se outro processo estiver com
  o banco aberto, o bloqueio é recusado e nada é alterado; uma vez obtido, nenhum outro processo
  lê ou escreve até o fim. Assim, nenhuma transação pode ocorrer entre o backup e a conversão.
- A cópia de restauração (zenith-snapshot.sqlite3) é gerada pela API oficial de backup do
  SQLite, que copia um retrato consistente de todas as transações confirmadas (inclusive as que
  ainda estavam só no arquivo -wal), e é gravada no modo DELETE.
- Ao final, confere integridade, contagem de registros de todas as tabelas e o SHA-256 de cada
  documento cifrado.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

TABELAS = ["users", "accounts", "documents", "transactions", "category_rules", "audit_log", "indicator_cache", "login_attempts"]
SUFIXOS = ("", "-wal", "-shm", "-journal")


class Falha(Exception):
    """Erro esperado, com mensagem para a pessoa que executa o script."""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for bloco in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def contagens(conn: sqlite3.Connection) -> dict:
    existentes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABELAS if t in existentes}


def hashes_documentos(pasta: Path) -> dict:
    if not pasta.is_dir():
        return {}
    return {p.name: sha256(p) for p in sorted(pasta.iterdir()) if p.is_file()}


def tamanho(p: Path) -> str:
    return f"{p.stat().st_size / 1024:.1f} KB" if p.exists() else "não existe"


def ler_copia(banco: Path, pasta_privada: Path) -> tuple[str, dict, str]:
    """Lê modo, registros e integridade a partir de uma CÓPIA (banco + -wal).

    Abrir um banco WAL, mesmo só para leitura, reescreve o índice -shm; por isso o
    diagnóstico nunca abre o original. A cópia fica numa pasta privada (700) e é apagada.
    """
    tmp = Path(tempfile.mkdtemp(prefix=".zenith-leitura-", dir=pasta_privada))
    try:
        for sufixo in ("", "-wal"):
            origem = Path(str(banco) + sufixo)
            if origem.exists():
                shutil.copy2(origem, tmp / ("z.sqlite3" + sufixo))
        conn = sqlite3.connect(tmp / "z.sqlite3")
        try:
            modo = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
            return modo, contagens(conn), conn.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            conn.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def bloqueio_exclusivo(banco: Path) -> sqlite3.Connection:
    """Abre o banco com bloqueio exclusivo mantido até fechar a conexão.

    Com locking_mode=EXCLUSIVE, o bloqueio obtido por BEGIN EXCLUSIVE continua após o COMMIT.
    Se outro processo estiver com o banco aberto, o SQLite recusa (timeout 0) e nada muda.
    """
    conn = sqlite3.connect(banco, timeout=0, isolation_level=None)
    try:
        conn.execute("PRAGMA locking_mode = EXCLUSIVE")
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("COMMIT")
    except sqlite3.OperationalError as exc:
        conn.close()
        raise Falha(
            f"Não foi possível obter acesso exclusivo ao banco ({exc}). Provavelmente o web app ainda está "
            "ativo. Nada foi alterado. Desative o web app e rode o comando de novo."
        ) from exc
    return conn


def caminho_backup(dados: Path) -> Path:
    # mkdtemp cria o diretório atomicamente e evita colisões quando execuções
    # interrompidas/repetidas ocorrem no mesmo segundo.
    prefixo = f"zenith-backup-{datetime.now():%Y%m%d-%H%M%S}-"
    return Path(tempfile.mkdtemp(prefix=prefixo, dir=dados.parent))


def diagnostico(banco: Path, dados: Path) -> tuple[str, dict, dict]:
    print("== Diagnóstico (lido de uma cópia; o original não é aberto)")
    for sufixo in ("", "-wal", "-shm"):
        print(f"   {banco.name}{sufixo}: {tamanho(Path(str(banco) + sufixo))}")
    modo, antes, integridade = ler_copia(banco, dados.parent)
    docs = hashes_documentos(dados / "documentos")
    print(f"   modo do diário: {modo} | integridade: {integridade}")
    print(f"   registros: {antes}")
    print(f"   documentos cifrados: {len(docs)} arquivo(s)")
    if integridade != "ok":
        raise Falha("O banco não passou na verificação de integridade. Nada foi alterado. Peça ajuda antes de continuar.")
    return modo, antes, docs


def converter(banco: Path, dados: Path, antes: dict, docs_antes: dict) -> Path:
    necessario = sum(p.stat().st_size for p in dados.rglob("*") if p.is_file()) * 3 + 5 * 1024 * 1024
    if shutil.disk_usage(dados).free < necessario:
        raise Falha("Espaço livre insuficiente para o backup. Nada foi alterado.")

    conn = bloqueio_exclusivo(banco)  # a partir daqui, nenhum outro processo acessa o banco
    try:
        if contagens(conn) != antes:
            raise Falha("O banco mudou desde o diagnóstico. Nada foi alterado. Rode o diagnóstico de novo.")

        destino = caminho_backup(dados)
        print(f"== Backup em {destino} (sob bloqueio exclusivo)")
        # 1) Cópia de restauração: retrato consistente pela API do SQLite, gravado em modo DELETE.
        snapshot = destino / "zenith-snapshot.sqlite3"
        dst = sqlite3.connect(snapshot)
        try:
            conn.backup(dst)
            dst.execute("PRAGMA journal_mode = DELETE")
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and contagens(dst) == antes
        finally:
            dst.close()
        os.chmod(snapshot, 0o600)
        if not ok:
            raise Falha("A cópia de restauração não conferiu com o banco. A conversão NÃO foi feita.")
        print("   zenith-snapshot.sqlite3: integridade ok, registros iguais, modo DELETE")
        # 2) Registro bruto dos arquivos, como estavam (apenas para auditoria; não é usado para restaurar).
        bruto = destino / "arquivos-originais"
        bruto.mkdir(mode=0o700)
        for sufixo in ("", "-wal", "-shm"):
            origem = Path(str(banco) + sufixo)
            if origem.exists():
                shutil.copy2(origem, bruto / origem.name)
        # 3) Documentos cifrados.
        if (dados / "documentos").is_dir():
            shutil.copytree(dados / "documentos", destino / "documentos", copy_function=shutil.copy2)
        if hashes_documentos(destino / "documentos") != docs_antes:
            raise Falha("A cópia dos documentos não conferiu. A conversão NÃO foi feita.")
        print(f"   documentos: {len(docs_antes)} arquivo(s) copiados e conferidos (SHA-256)")

        print("== Conversão")
        novo = conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0].lower()
        if novo != "delete":
            raise Falha(f"O SQLite não converteu (modo atual: {novo}). Nada foi alterado.")
        depois = contagens(conn)
        integ = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()

    docs_depois = hashes_documentos(dados / "documentos")
    print(f"   modo do diário: delete | integridade: {integ}")
    print(f"   registros: {depois}")
    if integ == "ok" and depois == antes and docs_depois == docs_antes:
        print("== Concluído: registros idênticos e documentos cifrados intactos (SHA-256 iguais).")
        print(f"   Mantenha o backup em {destino} até confirmar que o site funciona.")
        return destino
    raise Falha(
        "A conferência encontrou diferença. Não reative o site. Restaure o backup com:\n"
        f"   python deploy/converter_banco.py --restaurar {destino}"
    )


def restaurar(banco: Path, dados: Path, backup: Path) -> None:
    snapshot = backup / "zenith-snapshot.sqlite3"
    if not snapshot.exists():
        raise Falha(f"{snapshot} não encontrado. Nada foi alterado.")
    s = sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True)
    try:
        modo = s.execute("PRAGMA journal_mode").fetchone()[0].lower()
        esperado = contagens(s)
        integ = s.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        s.close()
    if integ != "ok" or modo != "delete":
        raise Falha(f"A cópia de restauração não está apta (integridade: {integ}, modo: {modo}). Nada foi alterado.")

    # O web app deve estar desativado. Além disso, o bloqueio exclusivo sobre o banco atual
    # recusa a restauração se houver uma operação em andamento e impede novas operações nele
    # até a troca terminar. (O Zenith não mantém conexões abertas entre requisições.)
    trava = bloqueio_exclusivo(banco) if banco.exists() else None
    guarda = dados / f"antes-da-restauracao-{datetime.now():%Y%m%d-%H%M%S}"
    try:
        tmp = dados / ".zenith-restaurando.sqlite3"
        shutil.copy2(snapshot, tmp)
        os.chmod(tmp, 0o600)
        guarda.mkdir(mode=0o700)
        for sufixo in SUFIXOS:  # move (não apaga) o banco atual e os arquivos auxiliares
            atual = Path(str(banco) + sufixo)
            if atual.exists():
                atual.rename(guarda / atual.name)
        os.replace(tmp, banco)  # troca atômica no mesmo diretório
    finally:
        if trava is not None:
            trava.close()  # libera o bloqueio do arquivo antigo, já guardado

    c = sqlite3.connect(banco)
    try:
        ok = (c.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and contagens(c) == esperado
              and c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete")
    finally:
        c.close()

    # Documentos: só repõe arquivos ausentes ou diferentes; os atuais divergentes vão para a guarda.
    if (backup / "documentos").is_dir():
        (dados / "documentos").mkdir(mode=0o700, exist_ok=True)
        for arq in sorted((backup / "documentos").iterdir()):
            atual = dados / "documentos" / arq.name
            if atual.exists() and sha256(atual) == sha256(arq):
                continue
            if atual.exists():
                (guarda / "documentos").mkdir(mode=0o700, exist_ok=True)
                atual.rename(guarda / "documentos" / arq.name)
            shutil.copy2(arq, atual)
        ok = ok and all(sha256(dados / "documentos" / a.name) == sha256(a) for a in (backup / "documentos").iterdir())
    if not ok:
        raise Falha(f"A restauração não conferiu. Os arquivos anteriores estão guardados em {guarda}.")
    print(f"== Restauração concluída: banco em modo DELETE, registros {esperado}.")
    print(f"   Os arquivos que estavam em uso foram guardados (não apagados) em {guarda}.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dados", default=os.environ.get("ZENITH_DATA_DIR", str(Path.home() / "zenith-dados")))
    grupo = ap.add_mutually_exclusive_group()
    grupo.add_argument("--executar", action="store_true", help="faz o backup e a conversão")
    grupo.add_argument("--restaurar", metavar="PASTA_DE_BACKUP", help="restaura um backup gerado por este script")
    args = ap.parse_args(argv)

    dados = Path(args.dados).expanduser()
    banco = dados / "zenith.sqlite3"
    try:
        if args.restaurar:
            restaurar(banco, dados, Path(args.restaurar).expanduser())
            return 0
        if not banco.exists():
            raise Falha(f"Banco não encontrado em {banco}. Nada foi feito.")
        modo, antes, docs = diagnostico(banco, dados)
        if modo != "wal":
            print("O banco já está fora do modo WAL. Nenhuma conversão é necessária.")
            return 0
        if not args.executar:
            print("Somente diagnóstico. Para fazer backup e converter, rode novamente com --executar (web app desativado).")
            return 0
        converter(banco, dados, antes, docs)
        return 0
    except Falha as exc:
        print(f"ERRO: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
