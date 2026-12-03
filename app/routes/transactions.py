from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from ..db import get_db, now_iso
from ..finance import categories as cat
from ..finance import narrative
from ..finance.categories import CATEGORY_KEYS, merchant_key
from ..reports import transactions_csv
from ..security import current_user_id, login_required
from ._common import resolve_period
from .app_pages import apply_rule

bp = Blueprint("transactions", __name__)

SORTS = {
    "data_desc": "t.date DESC, t.id DESC", "data_asc": "t.date ASC, t.id ASC",
    "valor_desc": "ABS(t.amount_cents) DESC", "valor_asc": "ABS(t.amount_cents) ASC",
    "descricao": "t.description_original COLLATE NOCASE ASC",
}
PAGE = 50


def _query(uid: int):
    per = resolve_period(uid)
    where, args = ["t.user_id=?", "t.status='confirmado'"], [uid]
    p = per["period"]
    if p.start:
        where.append("t.date>=?"); args.append(p.start.isoformat())
    if p.end:
        where.append("t.date<=?"); args.append(p.end.isoformat())
    f = {k: request.args.get(k, "") for k in ("q", "categoria", "tipo", "conta", "documento", "ordenar", "filtro")}
    if f["q"]:
        like = f"%{f['q'][:80]}%"
        where.append("(t.description_original LIKE ? OR t.description_simple LIKE ? OR t.notes LIKE ?)")
        args += [like, like, like]
    if f["categoria"] in CATEGORY_KEYS:
        where.append("t.category=?"); args.append(f["categoria"])
    if f["tipo"] == "entrada":
        where.append("t.amount_cents>0 AND t.is_transfer=0")
    elif f["tipo"] == "saida":
        where.append("t.amount_cents<0 AND t.is_transfer=0")
    elif f["tipo"] == "transferencia":
        where.append("t.is_transfer=1")
    if f["conta"].isdigit():
        where.append("t.account_id=?"); args.append(int(f["conta"]))
    if f["documento"].isdigit():
        where.append("t.document_id=?"); args.append(int(f["documento"]))
    if f["filtro"] == "dups":
        where.append("t.duplicate_of IS NOT NULL")
    elif f["filtro"] == "lowconf":
        where.append("t.category_source='sugestao' AND t.category_confidence<0.5")
    order = SORTS.get(f["ordenar"], SORTS["data_desc"])
    return per, f, " AND ".join(where), args, order


@bp.get("/extrato")
@login_required
def statement():
    uid = current_user_id()
    db = get_db()
    per, f, where, args, order = _query(uid)
    page = max(1, request.args.get("pagina", 1, type=int))
    total = db.execute(f"SELECT COUNT(*), COALESCE(SUM(CASE WHEN amount_cents>0 AND is_transfer=0 THEN amount_cents END),0),"
                       f" COALESCE(SUM(CASE WHEN amount_cents<0 AND is_transfer=0 THEN -amount_cents END),0)"
                       f" FROM transactions t WHERE {where}", args).fetchone()
    rows = db.execute(
        f"""SELECT t.*, a.name account_name, d.original_name doc_name FROM transactions t
            LEFT JOIN accounts a ON a.id=t.account_id LEFT JOIN documents d ON d.id=t.document_id
            WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""", [*args, PAGE, (page - 1) * PAGE]).fetchall()
    accounts = db.execute("SELECT id, name FROM accounts WHERE user_id=? ORDER BY name", (uid,)).fetchall()
    docs = db.execute("SELECT id, original_name FROM documents WHERE user_id=? AND status='confirmado' ORDER BY id DESC", (uid,)).fetchall()
    pages = max(1, -(-total[0] // PAGE))
    has_any = db.execute("SELECT 1 FROM transactions WHERE user_id=? AND status='confirmado' LIMIT 1", (uid,)).fetchone()
    pending_docs = db.execute(
        """SELECT d.id, d.original_name, d.created_at, COUNT(t.id) AS transaction_count
           FROM documents d LEFT JOIN transactions t ON t.document_id=d.id
           WHERE d.user_id=? AND d.status='revisao'
           GROUP BY d.id ORDER BY d.id DESC LIMIT 5""",
        (uid,),
    ).fetchall()
    return render_template("app/statement.html", rows=rows, f=f, per=per, accounts=accounts, docs=docs,
                           pending_docs=pending_docs, page=page, pages=pages, total=total,
                           has_any=bool(has_any), active="extrato",
                           keep={k: v for k, v in f.items() if v})


@bp.get("/extrato/exportar.csv")
@login_required
def export_csv():
    uid = current_user_id()
    per, f, where, args, order = _query(uid)
    rows = get_db().execute(
        f"""SELECT t.*, a.name account_name, d.original_name doc_name FROM transactions t
            LEFT JOIN accounts a ON a.id=t.account_id LEFT JOIN documents d ON d.id=t.document_id
            WHERE {where} ORDER BY {order}""", args).fetchall()
    body = transactions_csv([dict(r) for r in rows])
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=zenith-extrato.csv"})


def _tx(uid: int, tx_id: int):
    r = get_db().execute(
        """SELECT t.*, a.name account_name, d.original_name doc_name, d.format doc_format, d.method doc_method
           FROM transactions t LEFT JOIN accounts a ON a.id=t.account_id LEFT JOIN documents d ON d.id=t.document_id
           WHERE t.id=? AND t.user_id=? AND t.status='confirmado'""", (tx_id, uid)).fetchone()
    if r is None:
        abort(404)
    return dict(r)


@bp.route("/extrato/<int:tx_id>", methods=["GET", "POST"])
@login_required
def detail(tx_id: int):
    uid = current_user_id()
    db = get_db()
    tx = _tx(uid, tx_id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update":
            c = request.form.get("category")
            notes = request.form.get("notes", "").strip()[:500] or None
            transfer = 1 if request.form.get("transfer") else 0
            upd = {"notes": notes, "updated_at": now_iso()}
            if c in CATEGORY_KEYS and c != tx["category"]:
                upd.update(category=c, category_source="usuario", category_confidence=1.0)
            if transfer != tx["is_transfer"]:
                upd.update(is_transfer=transfer,
                           transfer_reason="Marcado por você como transferência entre suas contas." if transfer else None)
            cols = ", ".join(f"{k}=?" for k in upd)
            db.execute(f"UPDATE transactions SET {cols} WHERE id=? AND user_id=?", (*upd.values(), tx_id, uid))
            msg = "Lançamento atualizado."
            if request.form.get("make_rule") and c in CATEGORY_KEYS:
                key = merchant_key(tx["description_original"])
                if len(key) >= 3:
                    db.execute("INSERT INTO category_rules(user_id, pattern, category, created_at) VALUES (?,?,?,?) "
                               "ON CONFLICT(user_id, pattern) DO UPDATE SET category=excluded.category",
                               (uid, key, c, now_iso()))
                    n = apply_rule(uid, key, c)
                    msg += f" Regra criada para \"{key}\": {n} lançamento(s) semelhante(s) atualizado(s)."
            db.commit()
            flash(msg, "ok")
        elif action == "not_duplicate":
            db.execute("UPDATE transactions SET duplicate_of=NULL WHERE id=? AND user_id=?", (tx_id, uid))
            db.commit()
            flash("Marcado como não duplicado.", "ok")
        elif action == "delete":
            db.execute("DELETE FROM transactions WHERE id=? AND user_id=?", (tx_id, uid))
            db.commit()
            flash("Lançamento removido do seu extrato. O documento original não foi alterado.", "ok")
            return redirect(url_for("transactions.statement"))
        return redirect(url_for("transactions.detail", tx_id=tx_id))
    similar = db.execute(
        """SELECT id, date, amount_cents, description_simple, description_original FROM transactions
           WHERE user_id=? AND status='confirmado' AND id!=? ORDER BY date DESC""", (uid, tx_id)).fetchall()
    key = merchant_key(tx["description_original"])
    similar = [s for s in similar if key and merchant_key(s["description_original"]) == key][:8]
    dup = None
    if tx["duplicate_of"]:
        dup = db.execute("SELECT id, date, amount_cents, description_original FROM transactions WHERE id=? AND user_id=?",
                         (tx["duplicate_of"], uid)).fetchone()
    import json

    from ..storage import decrypt_text

    try:
        raw = json.loads(decrypt_text(tx["raw"]) or "{}")
    except ValueError:
        raw = {}
    return render_template("app/transaction.html", tx=tx, explain=narrative.explain_transaction(tx), similar=similar,
                           merchant=key, dup=dup, raw=raw, issues=json.loads(tx["issues"] or "[]"), active="extrato",
                           cats=cat.CATEGORIES)
