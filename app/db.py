"""Acesso ao banco SQLite.

Toda consulta a dados financeiros recebe o user_id explicitamente: o
isolamento entre usuários é aplicado na camada de dados, não só nas rotas.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from flask import current_app, g

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    consent_at TEXT NOT NULL,
    consent_version TEXT NOT NULL,
    session_version INTEGER NOT NULL DEFAULT 1,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    pref_hide_values INTEGER NOT NULL DEFAULT 0,
    pref_retention_days INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    institution TEXT,
    external_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_accounts_user ON accounts(user_id);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT,
    sha256 TEXT NOT NULL,
    format TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,            -- revisao | confirmado | descartado
    method TEXT,                     -- leitura estruturada | texto do PDF | OCR
    warnings TEXT,                   -- JSON com avisos da leitura
    statement_balance_cents INTEGER, -- saldo final informado no documento
    statement_balance_date TEXT,
    period_start TEXT,
    period_end TEXT,
    created_at TEXT NOT NULL,
    confirmed_at TEXT,
    file_deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_documents_user ON documents(user_id);
CREATE INDEX IF NOT EXISTS ix_documents_hash ON documents(user_id, sha256);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    status TEXT NOT NULL,            -- revisao | confirmado
    row_ref TEXT,                    -- linha/página de origem no documento
    date TEXT,                       -- ISO (AAAA-MM-DD); NULL se não identificada
    description_original TEXT NOT NULL,
    description_simple TEXT,
    amount_cents INTEGER,            -- positivo entrada, negativo saída; NULL se não identificado
    balance_cents INTEGER,           -- saldo informado na linha, quando houver
    category TEXT,
    category_source TEXT,            -- sugestao | usuario | regra
    category_confidence REAL,
    is_transfer INTEGER NOT NULL DEFAULT 0,
    transfer_reason TEXT,
    fingerprint TEXT,
    duplicate_of INTEGER,
    include INTEGER NOT NULL DEFAULT 1,
    issues TEXT,                     -- JSON: o que precisa de revisão
    notes TEXT,
    raw TEXT,                        -- linha original como lida (JSON)
    created_at TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_tx_user_status_date ON transactions(user_id, status, date);
CREATE INDEX IF NOT EXISTS ix_tx_user_fp ON transactions(user_id, fingerprint);
CREATE INDEX IF NOT EXISTS ix_tx_doc ON transactions(document_id);

CREATE TABLE IF NOT EXISTS category_rules (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL,
    category TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, pattern)
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_login_attempts_key ON login_attempts(key, at);

CREATE TABLE IF NOT EXISTS indicator_cache (
    series TEXT PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    user_id INTEGER,
    action TEXT NOT NULL,
    at TEXT NOT NULL
);
"""


# Migrações não destrutivas: apenas acrescentam colunas que faltam em bancos criados por
# versões anteriores. Nenhuma tabela é recriada e nenhum dado é apagado.
MIGRATIONS: list[tuple[str, str, str]] = [
    ("documents", "opening_balance_cents", "INTEGER"),   # saldo inicial informado no documento
    ("documents", "opening_balance_date", "TEXT"),
    ("documents", "unparsed", "TEXT"),                   # JSON: linhas que não viraram lançamento
    ("transactions", "origin", "TEXT NOT NULL DEFAULT 'documento'"),  # documento | manual
    ("documents", "reconciliation", "TEXT"),             # JSON: resultado registrado na confirmação
]


def migrate(conn: sqlite3.Connection) -> list[str]:
    applied = []
    for table, column, decl in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            applied.append(f"{table}.{column}")
    return applied


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path) -> sqlite3.Connection:
    # Diário no modo padrão (DELETE), e não WAL: o WAL depende de memória compartilhada
    # e não funciona em sistemas de arquivos de rede, como o do PythonAnywhere.
    # O modo do diário fica gravado no arquivo e é ajustado uma vez em init_db().
    conn = sqlite3.connect(str(path), detect_types=0, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(path) -> None:
    import os

    conn = connect(path)
    try:
        # Bancos criados por versões anteriores estão em WAL. A conversão aplica o
        # conteúdo do arquivo -wal ao banco principal, sem apagar nem recriar dados.
        if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
            # O SQLite só troca o modo com acesso exclusivo: com outra conexão aberta,
            # ele recusa sem alterar nada. Nesse caso, paramos com uma mensagem clara.
            try:
                novo = conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0].lower()
            except sqlite3.OperationalError:
                novo = "wal"
            if novo != "delete":
                raise RuntimeError(
                    "O banco ainda está em modo WAL e não pôde ser convertido porque há outra conexão aberta. "
                    "Desative o web app e execute: python deploy/converter_banco.py --executar"
                )
        conn.executescript(SCHEMA)
        migrate(conn)
        conn.commit()
    finally:
        conn.close()
    # Somente o usuário do processo pode ler o banco (inclui -wal e -shm).
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(f"{path}{suffix}", 0o600)
        except OSError:
            pass


def audit(user_id: int | None, action: str) -> None:
    """Registro de auditoria SEM dados financeiros (apenas a ação)."""
    db = get_db()
    db.execute("INSERT INTO audit_log(user_id, action, at) VALUES (?,?,?)", (user_id, action, now_iso()))
    db.commit()
