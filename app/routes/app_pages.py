import io
import json
import zipfile

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, session, url_for

from .. import ai
from ..db import audit, get_db, now_iso
from ..finance import analytics as an
from ..finance import categories as cat
from ..finance import narrative
from ..finance.categories import CATEGORY_KEYS
from ..security import current_user_id, hash_password, login_required, logout_user, password_problems, verify_password
from ..storage import delete_file
from ._common import json_script, resolve_period

bp = Blueprint("app_pages", __name__)


def dashboard_context(uid: int, per: dict) -> dict:
    txs = an.load(uid, per["period"])
    t = an.totals(txs)
    months = an.by_month(txs)
    cats = an.by_category(txs)
    all_txs = an.load(uid)
    rec = an.recurring(all_txs)
    balance = an.consolidated_balance(uid)
    prev = an.load(uid, per["prev"]) if per["prev"] else []
    comparison = an.compare(txs, prev) if per["prev"] and prev else None
    series = an.balance_series(uid, txs)
    alerts = an.alerts(txs, months, uid)
    return {"t": t, "months": months, "cats": cats, "rec": rec, "balance": balance, "comparison": comparison,
            "series": series, "top": an.top_expenses(txs, 6), "alerts": alerts,
            "summary": narrative.summary(t, cats, months, rec, balance, per["label"], comparison, series, len(alerts)),
            "txs": txs}


@bp.get("/painel")
@login_required
def dashboard():
    uid = current_user_id()
    db = get_db()
    pending = db.execute("SELECT * FROM documents WHERE user_id=? AND status='revisao' ORDER BY id DESC", (uid,)).fetchall()
    per = resolve_period(uid, default="tudo")
    if per["first"] is None:
        return render_template("app/dashboard_empty.html", pending=pending, active="painel")
    ctx = dashboard_context(uid, per)
    ai_text = None
    if ai.enabled():
        ai_text = ai.narrate([s["text"] for s in ctx["summary"]])
    charts = {
        "months": ctx["months"],
        "cats": [{"label": c["label"], "value": c["total"], "color": c["color"]} for c in ctx["cats"]],
        "series": ctx["series"],
    }
    return render_template("app/dashboard.html", per=per, pending=pending, ai_text=ai_text,
                           charts=json_script(charts, "chart-data"), active="painel", **ctx)


@bp.route("/categorias", methods=["GET", "POST"])
@login_required
def categories():
    uid = current_user_id()
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_rule":
            pattern = cat.norm(request.form.get("pattern", ""))[:60].strip()
            category = request.form.get("category")
            if len(pattern) < 3 or category not in CATEGORY_KEYS:
                flash("Informe um trecho de descrição com pelo menos 3 letras e uma categoria válida.", "erro")
            else:
                db.execute(
                    "INSERT INTO category_rules(user_id, pattern, category, created_at) VALUES (?,?,?,?) "
                    "ON CONFLICT(user_id, pattern) DO UPDATE SET category=excluded.category",
                    (uid, pattern, category, now_iso()),
                )
                n = apply_rule(uid, pattern, category)
                db.commit()
                flash(f"Regra salva. {n} lançamento(s) atualizado(s).", "ok")
        elif action == "delete_rule":
            db.execute("DELETE FROM category_rules WHERE id=? AND user_id=?", (request.form.get("rule_id", type=int), uid))
            db.commit()
            flash("Regra removida. Os lançamentos já classificados mantêm a categoria atual.", "ok")
        return redirect(url_for("app_pages.categories"))
    per = resolve_period(uid)
    txs = an.load(uid, per["period"])
    sums = {c["key"]: c for c in an.by_category(txs)}
    income = {}
    for x in txs:
        if x["amount_cents"] > 0 and not x["is_transfer"]:
            income[x["category"]] = income.get(x["category"], 0) + x["amount_cents"]
    counts = {r["category"]: r["n"] for r in db.execute(
        "SELECT category, COUNT(*) n FROM transactions WHERE user_id=? AND status='confirmado' GROUP BY category", (uid,))}
    rules = db.execute("SELECT * FROM category_rules WHERE user_id=? ORDER BY created_at DESC", (uid,)).fetchall()
    rows = []
    for k, (label, ic, color, nature) in cat.CATEGORIES.items():
        rows.append({"key": k, "label": label, "icon": ic, "color": color, "nature": nature,
                     "spent": sums.get(k, {}).get("total", 0), "share": sums.get(k, {}).get("share", 0),
                     "income": income.get(k, 0), "count": counts.get(k, 0)})
    return render_template("app/categories.html", rows=rows, rules=rules, per=per, active="categorias")


def apply_rule(uid: int, pattern: str, category: str) -> int:
    """Aplica a regra a lançamentos cuja categoria ainda não foi definida manualmente."""
    db = get_db()
    rows = db.execute(
        "SELECT id, description_original FROM transactions WHERE user_id=? AND category_source!='usuario'", (uid,)
    ).fetchall()
    n = 0
    for r in rows:
        if pattern in cat.norm(r["description_original"]):
            db.execute(
                "UPDATE transactions SET category=?, category_source='regra', category_confidence=1.0, updated_at=? "
                "WHERE id=? AND user_id=?", (category, now_iso(), r["id"], uid))
            n += 1
    return n


@bp.route("/configuracoes", methods=["GET", "POST"])
@login_required
def settings():
    uid = current_user_id()
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "rename_account":
            name = request.form.get("name", "").strip()[:60]
            if name:
                db.execute("UPDATE accounts SET name=? WHERE id=? AND user_id=?", (name, request.form.get("account_id", type=int), uid))
                flash("Conta renomeada.", "ok")
        elif action == "add_account":
            name = request.form.get("name", "").strip()[:60]
            if name:
                db.execute("INSERT INTO accounts(user_id, name, institution, created_at) VALUES (?,?,?,?)",
                           (uid, name, request.form.get("institution", "").strip()[:60] or None, now_iso()))
                flash("Conta adicionada.", "ok")
        elif action == "prefs":
            hide = 1 if request.form.get("hide_values") else 0
            ret = request.form.get("retention")
            ret_val = None if ret == "padrao" else int(ret) if ret in ("0", "30", "90", "365") else None
            db.execute("UPDATE users SET pref_hide_values=?, pref_retention_days=? WHERE id=?", (hide, ret_val, uid))
            flash("Preferências salvas.", "ok")
        db.commit()
        return redirect(url_for("app_pages.settings"))
    accounts = db.execute(
        """SELECT a.*, (SELECT COUNT(*) FROM transactions t WHERE t.account_id=a.id AND t.status='confirmado') n
           FROM accounts a WHERE a.user_id=? ORDER BY a.name""", (uid,)).fetchall()
    return render_template("app/settings.html", accounts=accounts, active="configuracoes",
                           default_retention=current_app.config["DOCUMENT_RETENTION_DAYS"])


@bp.route("/perfil", methods=["GET", "POST"])
@login_required
def profile():
    uid = current_user_id()
    db = get_db()
    errors = {}
    if request.method == "POST":
        action = request.form.get("action")
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if action == "name":
            name = request.form.get("name", "").strip()[:80]
            if len(name) >= 2:
                db.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
                db.commit()
                flash("Nome atualizado.", "ok")
            return redirect(url_for("app_pages.profile"))
        if action == "password":
            if not verify_password(user["password_hash"], request.form.get("current", "")):
                errors["current"] = "Senha atual incorreta."
            probs = password_problems(request.form.get("new", ""), user["email"])
            if probs:
                errors["new"] = " ".join(probs)
            if not errors:
                db.execute("UPDATE users SET password_hash=?, session_version=session_version+1 WHERE id=?",
                           (hash_password(request.form["new"]), uid))
                db.commit()
                session["sv"] = user["session_version"] + 1
                audit(uid, "senha_alterada")
                flash("Senha alterada. Outras sessões abertas foram encerradas.", "ok")
                return redirect(url_for("app_pages.profile"))
        if action == "logout_all":
            db.execute("UPDATE users SET session_version=session_version+1 WHERE id=?", (uid,))
            db.commit()
            logout_user()
            flash("Todas as sessões foram encerradas.", "ok")
            return redirect(url_for("auth.login"))
        if action == "delete_account":
            if request.form.get("confirm", "").strip().upper() != "EXCLUIR" or not verify_password(
                user["password_hash"], request.form.get("password", "")
            ):
                errors["delete"] = "Digite EXCLUIR e sua senha para confirmar."
            else:
                for d in db.execute("SELECT stored_name FROM documents WHERE user_id=?", (uid,)).fetchall():
                    delete_file(d["stored_name"])
                db.execute("DELETE FROM users WHERE id=?", (uid,))
                db.execute("DELETE FROM audit_log WHERE user_id=?", (uid,))
                db.commit()
                logout_user()
                flash("Sua conta e todos os seus dados foram excluídos definitivamente.", "ok")
                return redirect(url_for("public.home"))
    stats = db.execute(
        """SELECT (SELECT COUNT(*) FROM documents WHERE user_id=:u) docs,
                  (SELECT COUNT(*) FROM documents WHERE user_id=:u AND stored_name IS NOT NULL) files,
                  (SELECT COUNT(*) FROM transactions WHERE user_id=:u) txs,
                  (SELECT COUNT(*) FROM category_rules WHERE user_id=:u) rules""", {"u": uid}).fetchone()
    log = db.execute("SELECT action, at FROM audit_log WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()
    return render_template("app/profile.html", errors=errors, stats=stats, log=log, active="perfil"), (400 if errors else 200)


@bp.get("/perfil/exportar-dados")
@login_required
def export_my_data():
    """Portabilidade (LGPD art. 18): todos os dados do usuário em JSON + CSV, num ZIP."""
    uid = current_user_id()
    db = get_db()
    user = dict(db.execute("SELECT id, email, name, consent_at, consent_version, created_at FROM users WHERE id=?", (uid,)).fetchone())
    data = {
        "usuario": user,
        "contas": [dict(r) for r in db.execute("SELECT id, name, institution, external_id, created_at FROM accounts WHERE user_id=?", (uid,))],
        "documentos": [dict(r) for r in db.execute(
            "SELECT id, original_name, format, size_bytes, status, method, period_start, period_end, created_at, confirmed_at, file_deleted_at FROM documents WHERE user_id=?", (uid,))],
        "lancamentos": [dict(r) for r in db.execute(
            "SELECT id, document_id, account_id, status, date, description_original, description_simple, amount_cents, balance_cents, category, category_source, is_transfer, notes FROM transactions WHERE user_id=?", (uid,))],
        "regras": [dict(r) for r in db.execute("SELECT pattern, category, created_at FROM category_rules WHERE user_id=?", (uid,))],
        "observacao": "Valores em centavos (amount_cents). Positivo = entrada, negativo = saída.",
    }
    from ..reports import transactions_csv

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("meus-dados-zenith.json", json.dumps(data, ensure_ascii=False, indent=2))
        z.writestr("lancamentos.csv", transactions_csv(an.load(uid)))
    buf.seek(0)
    audit(uid, "exportacao_dados")
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="meus-dados-zenith.zip")
