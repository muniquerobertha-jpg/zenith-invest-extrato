from urllib.parse import urlparse

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db, now_iso
from ..security import (
    CONSENT_VERSION,
    clear_attempts,
    hash_password,
    login_user,
    logout_user,
    password_problems,
    register_failed_attempt,
    too_many_attempts,
    valid_email,
    verify_password,
)

bp = Blueprint("auth", __name__)

# Hash fixo para igualar o tempo de resposta quando o e-mail não existe.
_DUMMY_HASH = hash_password("senha-inexistente-zenith-123")


def _safe_next(target: str | None) -> str:
    if not target:
        return url_for("app_pages.dashboard")
    p = urlparse(target)
    if p.scheme or p.netloc or not target.startswith("/") or target.startswith("//"):
        return url_for("app_pages.dashboard")
    return target


@bp.route("/criar-conta", methods=["GET", "POST"])
def register():
    if g.get("user"):
        return redirect(url_for("app_pages.dashboard"))
    errors, form = {}, {}
    if request.method == "POST":
        form = {"name": request.form.get("name", "").strip()[:80], "email": request.form.get("email", "").strip().lower()[:254]}
        password = request.form.get("password", "")
        if len(form["name"]) < 2:
            errors["name"] = "Informe seu nome."
        if not valid_email(form["email"]):
            errors["email"] = "Informe um e-mail válido."
        probs = password_problems(password, form["email"])
        if probs:
            errors["password"] = " ".join(probs)
        if password != request.form.get("password2", ""):
            errors["password2"] = "As senhas não conferem."
        if not request.form.get("consent"):
            errors["consent"] = "É preciso concordar com a política de privacidade para criar a conta."
        db = get_db()
        if not errors and db.execute("SELECT 1 FROM users WHERE email=?", (form["email"],)).fetchone():
            errors["email"] = "Já existe uma conta com este e-mail. Tente entrar."
        if not errors:
            cur = db.execute(
                """INSERT INTO users(email, name, password_hash, consent_at, consent_version, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (form["email"], form["name"], hash_password(password), now_iso(), CONSENT_VERSION, now_iso()),
            )
            db.commit()
            user = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            login_user(user)
            audit(user["id"], "conta_criada")
            flash("Conta criada. Vamos importar seu primeiro extrato?", "ok")
            return redirect(url_for("imports.upload"))
    return render_template("auth/register.html", errors=errors, form=form), (400 if errors else 200)


@bp.route("/entrar", methods=["GET", "POST"])
def login():
    if g.get("user"):
        return redirect(url_for("app_pages.dashboard"))
    error, email = None, ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:254]
        password = request.form.get("password", "")
        if too_many_attempts(email):
            abort(429)
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        ok = verify_password(user["password_hash"] if user else _DUMMY_HASH, password) and user is not None
        if ok:
            clear_attempts(email)
            login_user(user)
            audit(user["id"], "login")
            return redirect(_safe_next(request.args.get("next")))
        register_failed_attempt(email)
        error = "E-mail ou senha incorretos."
    return render_template("auth/login.html", error=error, email=email), (401 if error else 200)


@bp.post("/sair")
def logout():
    uid = g.user["id"] if g.get("user") else None
    logout_user()
    if uid:
        audit(uid, "logout")
    flash("Você saiu da sua conta com segurança.", "ok")
    return redirect(url_for("public.home"))
