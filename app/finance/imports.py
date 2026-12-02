"""Fluxo de importação: leitura → revisão → confirmação.

Os lançamentos lidos ficam com status "revisao" até o usuário confirmar.
Só lançamentos confirmados entram no painel e nas análises.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import date, timedelta

from ..db import get_db, now_iso
from ..importers import ParseResult, parse_document
from ..importers.common import norm
from ..storage import encrypt_text
from . import categories as cat
from .simplify import simplify


class DuplicateDocument(Exception):
    def __init__(self, document_id: int, created_at: str, status: str):
        super().__init__("documento duplicado")
        self.document_id = document_id
        self.created_at = created_at
        self.status = status


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(account_key: str, d: date | None, amount: int | None, description: str, occurrence: int, external_id: str | None) -> str:
    if external_id:
        base = f"ext|{account_key}|{external_id}"
    else:
        base = f"row|{account_key}|{d.isoformat() if d else '-'}|{amount}|{norm(description)}|{occurrence}"
    return hashlib.sha256(base.encode()).hexdigest()[:32]


def user_rules(user_id: int) -> list[tuple[str, str]]:
    rows = get_db().execute(
        "SELECT pattern, category FROM category_rules WHERE user_id=? ORDER BY length(pattern) DESC", (user_id,)
    ).fetchall()
    return [(r["pattern"], r["category"]) for r in rows]


def _get_or_create_account(user_id: int, parsed: ParseResult, chosen_account_id: int | None) -> int | None:
    db = get_db()
    if chosen_account_id:
        row = db.execute(
            "SELECT id, institution, external_id FROM accounts WHERE id=? AND user_id=?",
            (chosen_account_id, user_id),
        ).fetchone()
        if row:
            # A conta pré-selecionada na tela não pode sobrescrever a instituição
            # e o número de conta identificados no próprio extrato.
            same_institution = (
                not parsed.institution
                or (row["institution"] or "").strip().casefold() == parsed.institution.strip().casefold()
            )
            same_account = (
                not parsed.account_id
                or re.sub(r"\\D", "", row["external_id"] or "") == re.sub(r"\\D", "", parsed.account_id)
            )
            if same_institution and same_account:
                return row["id"]
    if parsed.account_id:
        # O número da conta não é global: bancos diferentes podem ter a mesma
        # numeração. Só reutilizamos a conta quando instituição e identificador
        # coincidem; na ausência de instituição, exigimos também instituição vazia.
        row = db.execute(
            """SELECT id FROM accounts
               WHERE user_id=? AND external_id=?
                 AND lower(COALESCE(institution, ''))=lower(COALESCE(?, ''))
               ORDER BY id LIMIT 1""",
            (user_id, parsed.account_id, parsed.institution),
        ).fetchone()
        if row:
            return row["id"]
        name = f"{parsed.institution or 'Conta'} · final {re.sub(r'\D', '', parsed.account_id)[-4:] or parsed.account_id[-4:]}"
        cur = db.execute(
            "INSERT INTO accounts(user_id, name, institution, external_id, created_at) VALUES (?,?,?,?,?)",
            (user_id, name, parsed.institution, parsed.account_id, now_iso()),
        )
        return cur.lastrowid
    return None


def _own_transfer_hint(description: str, owner_name: str) -> str | None:
    d = norm(description)
    if re.search(r"(mesma titularidade|entre contas|transf.{0,10}propria|conta propria|mesmo titular)", d):
        return "A descrição indica transferência entre contas do mesmo titular."
    parts = [p for p in norm(owner_name).split() if len(p) >= 3]
    if len(parts) >= 2 and re.search(r"\b(pix|ted|doc|transf)", d):
        first, last = parts[0], parts[-1]
        if first in d and last in d:
            return "O destinatário/remetente tem o seu nome: provável transferência entre suas contas."
    return None


def stage_document(user_id: int, owner_name: str, filename: str, data: bytes, *, account_id: int | None, limits: dict, store) -> int:
    """Lê o documento e cria os lançamentos em revisão. Retorna o id do documento."""
    db = get_db()
    digest = sha256(data)
    dup = db.execute(
        "SELECT id, created_at, status FROM documents WHERE user_id=? AND sha256=? AND status!='descartado'",
        (user_id, digest),
    ).fetchone()
    if dup:
        raise DuplicateDocument(dup["id"], dup["created_at"], dup["status"])

    parsed = parse_document(filename, data, **limits)
    stored = None
    try:
        acc_id = _get_or_create_account(user_id, parsed, account_id)
        stored = store(data)
        doc_id = _stage_rows(db, user_id, owner_name, filename, data, digest, parsed, acc_id, stored)
        db.commit()
    except BaseException:
        # Tudo ou nada: sem documento parcial no banco e sem arquivo cifrado órfão no disco.
        db.rollback()
        if stored:
            from ..storage import delete_file

            delete_file(stored)
        raise
    return doc_id


def _stage_rows(db, user_id, owner_name, filename, data, digest, parsed, acc_id, stored) -> int:
    cur = db.execute(
        """INSERT INTO documents(user_id, account_id, original_name, stored_name, sha256, format, size_bytes, status,
               method, warnings, statement_balance_cents, statement_balance_date, period_start, period_end, created_at,
               opening_balance_cents, opening_balance_date, unparsed)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            user_id, acc_id, filename[:200], stored, digest, parsed.format, len(data), "revisao", parsed.method,
            json.dumps(parsed.warnings, ensure_ascii=False), parsed.statement_balance_cents,
            parsed.statement_balance_date.isoformat() if parsed.statement_balance_date else None,
            parsed.period_start.isoformat() if parsed.period_start else None,
            parsed.period_end.isoformat() if parsed.period_end else None, now_iso(),
            parsed.opening_balance_cents,
            parsed.opening_balance_date.isoformat() if parsed.opening_balance_date else None,
            json.dumps(parsed.unparsed, ensure_ascii=False),
        ),
    )
    doc_id = cur.lastrowid
    rules = user_rules(user_id)
    account_key = str(acc_id or f"doc-sem-conta-{parsed.account_id or ''}")
    occ: Counter = Counter()
    now = now_iso()
    for tx in parsed.transactions:
        key = (tx.date, tx.amount_cents, norm(tx.description))
        occ[key] += 1
        fp = fingerprint(account_key, tx.date, tx.amount_cents, tx.description, occ[key], tx.external_id)
        issues = list(tx.issues)
        existing = db.execute(
            "SELECT id FROM transactions WHERE user_id=? AND fingerprint=? AND status='confirmado' LIMIT 1",
            (user_id, fp),
        ).fetchone()
        duplicate_of = existing["id"] if existing else None
        if not existing and tx.date and tx.amount_cents is not None:
            # Mesmo valor, data e descrição em outra conta/documento: possível duplicidade.
            sim = db.execute(
                """SELECT id FROM transactions WHERE user_id=? AND status='confirmado' AND date=? AND amount_cents=?
                   AND lower(description_original)=lower(?) LIMIT 1""",
                (user_id, tx.date.isoformat(), tx.amount_cents, tx.description),
            ).fetchone()
            if sim:
                issues.append("Possível duplicidade: já existe um lançamento confirmado igual (data, valor e descrição).")
                duplicate_of = sim["id"]
        elif existing:
            issues.append("Este lançamento já foi importado antes. Ele ficará de fora, a menos que você o inclua.")
        s = cat.suggest(tx.description, tx.amount_cents, rules)
        transfer_reason = _own_transfer_hint(tx.description, owner_name)
        is_transfer = 0
        category = s.category
        if s.category == "investimentos":
            is_transfer, transfer_reason = 1, "Aplicação ou resgate: dinheiro movido para/de investimento, não é consumo."
        elif transfer_reason:
            is_transfer, category = 1, "transferencias"
        db.execute(
            """INSERT INTO transactions(user_id, document_id, account_id, status, row_ref, date, description_original,
                   description_simple, amount_cents, balance_cents, category, category_source, category_confidence,
                   is_transfer, transfer_reason, fingerprint, duplicate_of, include, issues, raw, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                user_id, doc_id, acc_id, "revisao", tx.row_ref, tx.date.isoformat() if tx.date else None,
                tx.description, simplify(tx.description), tx.amount_cents, tx.balance_cents, category, s.source,
                s.confidence, is_transfer, transfer_reason, fp, duplicate_of, 0 if existing else 1,
                json.dumps(issues, ensure_ascii=False), encrypt_text(json.dumps(tx.raw, ensure_ascii=False)[:4000]), now,
            ),
        )
    return doc_id



def can_auto_confirm(user_id: int, doc_id: int) -> bool:
    """Confirma automaticamente apenas formatos estruturados sem qualquer ambiguidade."""
    db = get_db()
    doc = db.execute(
        "SELECT format, unparsed FROM documents WHERE id=? AND user_id=? AND status='revisao'",
        (doc_id, user_id),
    ).fetchone()
    if not doc or doc["format"] not in {"OFX", "CSV", "XLSX"}:
        return False
    if json.loads(doc["unparsed"] or "[]"):
        return False
    rows = db.execute(
        "SELECT date, amount_cents, issues FROM transactions WHERE user_id=? AND document_id=? AND include=1",
        (user_id, doc_id),
    ).fetchall()
    if not rows:
        return False
    for row in rows:
        if not row["date"] or row["amount_cents"] is None or json.loads(row["issues"] or "[]"):
            return False
    if review_blockers(user_id, doc_id):
        return False
    # Só pula a revisão quando o próprio documento informa saldo inicial e final,
    # e a soma integral das movimentações fecha exatamente com o saldo bancário.
    # Saldos por linha, isoladamente, não substituem a conferência global do extrato.
    balances = db.execute(
        "SELECT opening_balance_cents, statement_balance_cents FROM documents WHERE id=? AND user_id=?",
        (doc_id, user_id),
    ).fetchone()
    if balances["opening_balance_cents"] is None or balances["statement_balance_cents"] is None:
        return False
    return reconcile_document(user_id, doc_id).get("status") == "conferido"


def review_blockers(user_id: int, doc_id: int) -> list[dict]:
    """Lançamentos incluídos que ainda não têm data ou valor — impedem a confirmação."""
    rows = get_db().execute(
        """SELECT id, row_ref FROM transactions WHERE user_id=? AND document_id=? AND include=1
           AND (date IS NULL OR amount_cents IS NULL)""",
        (user_id, doc_id),
    ).fetchall()
    return [dict(r) for r in rows]


def confirm_document(user_id: int, doc_id: int) -> int:
    db = get_db()
    doc = db.execute("SELECT * FROM documents WHERE id=? AND user_id=?", (doc_id, user_id)).fetchone()
    if not doc or doc["status"] != "revisao":
        raise ValueError("Documento não está em revisão.")
    if review_blockers(user_id, doc_id):
        raise ValueError("Há lançamentos sem data ou sem valor. Corrija ou exclua da importação antes de confirmar.")
    # A reconciliação é registrada antes de descartar as linhas excluídas (as duplicadas também
    # constam do extrato e entram na conta do saldo).
    recon = reconcile_document(user_id, doc_id)
    try:
        db.execute("DELETE FROM transactions WHERE user_id=? AND document_id=? AND include=0", (user_id, doc_id))
        n = db.execute(
            "UPDATE transactions SET status='confirmado', updated_at=? WHERE user_id=? AND document_id=?",
            (now_iso(), user_id, doc_id),
        ).rowcount
        db.execute("UPDATE documents SET status='confirmado', confirmed_at=?, reconciliation=? WHERE id=? AND user_id=?",
                   (now_iso(), json.dumps(recon, ensure_ascii=False), doc_id, user_id))
        db.commit()
    except BaseException:
        db.rollback()  # confirmação transacional: nada fica pela metade
        raise
    match_transfers(user_id)
    return n


def reconcile_document(user_id: int, doc_id: int) -> dict:
    from .reconcile import reconcile

    db = get_db()
    doc = db.execute("SELECT opening_balance_cents, statement_balance_cents FROM documents WHERE id=? AND user_id=?",
                     (doc_id, user_id)).fetchone()
    rows = [dict(r) for r in db.execute(
        """SELECT id, row_ref, amount_cents, balance_cents, include, duplicate_of, origin FROM transactions
           WHERE user_id=? AND document_id=? ORDER BY id""", (user_id, doc_id))]
    return reconcile(rows, doc["opening_balance_cents"], doc["statement_balance_cents"])


def add_manual_row(user_id: int, doc_id: int, d: date, description: str, amount_cents: int, category: str | None,
                   is_transfer: bool) -> int:
    """Inclui na revisão um lançamento informado pela pessoa (ex.: linha que o leitor não reconheceu)."""
    db = get_db()
    doc = db.execute("SELECT account_id FROM documents WHERE id=? AND user_id=? AND status='revisao'",
                     (doc_id, user_id)).fetchone()
    if doc is None:
        raise ValueError("Documento não está em revisão.")
    s = cat.suggest(description, amount_cents, user_rules(user_id))
    categoria = category if category in cat.CATEGORY_KEYS else s.category
    fonte = "usuario" if category in cat.CATEGORY_KEYS else s.source
    n = db.execute("SELECT COUNT(*) FROM transactions WHERE document_id=? AND origin='manual'", (doc_id,)).fetchone()[0]
    fp = fingerprint(str(doc["account_id"] or f"doc-{doc_id}"), d, amount_cents, description, 1000 + n + 1, None)
    cur = db.execute(
        """INSERT INTO transactions(user_id, document_id, account_id, status, row_ref, date, description_original,
               description_simple, amount_cents, category, category_source, category_confidence, is_transfer,
               transfer_reason, fingerprint, include, issues, raw, origin, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, doc_id, doc["account_id"], "revisao", "incluído por você", d.isoformat(), description,
         simplify(description), amount_cents, categoria, fonte, 1.0 if fonte == "usuario" else s.confidence,
         1 if is_transfer else 0, "Marcado por você como transferência entre suas contas." if is_transfer else None,
         fp, 1, json.dumps(["Lançamento incluído manualmente por você na revisão."], ensure_ascii=False),
         encrypt_text(json.dumps({"origem": "inclusão manual na revisão"}, ensure_ascii=False)), "manual", now_iso()),
    )
    db.commit()
    return cur.lastrowid


def match_transfers(user_id: int) -> int:
    """Marca pares saída/entrada de mesmo valor entre contas diferentes do usuário (até 3 dias)."""
    db = get_db()
    rows = db.execute(
        """SELECT id, account_id, date, amount_cents, is_transfer FROM transactions
           WHERE user_id=? AND status='confirmado' AND account_id IS NOT NULL AND date IS NOT NULL
           AND amount_cents IS NOT NULL AND category NOT IN ('investimentos') ORDER BY date""",
        (user_id,),
    ).fetchall()
    accounts = {r["account_id"] for r in rows}
    if len(accounts) < 2:
        return 0
    outs = [r for r in rows if r["amount_cents"] < 0]
    ins = [r for r in rows if r["amount_cents"] > 0]
    used: set[int] = set()
    marked = 0
    for o in outs:
        od = date.fromisoformat(o["date"])
        for i in ins:
            if i["id"] in used or i["account_id"] == o["account_id"] or i["amount_cents"] != -o["amount_cents"]:
                continue
            idate = date.fromisoformat(i["date"])
            if abs((idate - od).days) <= 3:
                reason = "Valor igual saiu de uma conta sua e entrou em outra conta sua em até 3 dias."
                for tid in (o["id"], i["id"]):
                    db.execute(
                        """UPDATE transactions SET is_transfer=1, transfer_reason=?,
                           category=CASE WHEN category_source='usuario' THEN category ELSE 'transferencias' END
                           WHERE id=? AND user_id=?""",
                        (reason, tid, user_id),
                    )
                used.add(i["id"])
                marked += 1
                break
    db.commit()
    return marked


def discard_document(user_id: int, doc_id: int, delete_file) -> None:
    db = get_db()
    doc = db.execute("SELECT * FROM documents WHERE id=? AND user_id=?", (doc_id, user_id)).fetchone()
    if not doc:
        raise ValueError("Documento não encontrado.")
    db.execute("DELETE FROM transactions WHERE user_id=? AND document_id=?", (user_id, doc_id))
    delete_file(doc["stored_name"])
    db.execute("DELETE FROM documents WHERE id=? AND user_id=?", (doc_id, user_id))
    db.commit()


def purge_expired_files(retention_days: int, delete_file) -> int:
    """Apaga arquivos originais mais antigos que a retenção (dados extraídos permanecem)."""
    db = get_db()
    rows = db.execute(
        """SELECT d.id, d.stored_name, d.created_at, u.pref_retention_days FROM documents d JOIN users u ON u.id=d.user_id
           WHERE d.stored_name IS NOT NULL""",
    ).fetchall()
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    n = 0
    for r in rows:
        days = r["pref_retention_days"] if r["pref_retention_days"] is not None else retention_days
        created = datetime.fromisoformat(r["created_at"])
        if now - created >= timedelta(days=days):
            delete_file(r["stored_name"])
            db.execute("UPDATE documents SET stored_name=NULL, file_deleted_at=? WHERE id=?", (now_iso(), r["id"]))
            n += 1
    db.commit()
    return n
