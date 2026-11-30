"""Autenticação, sessão, CSRF, limites de tentativa e cabeçalhos de segurança."""
from __future__ import annotations

import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, now_iso

CONSENT_VERSION = "2026-11"
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
MAX_ATTEMPTS = 8
ATTEMPT_WINDOW_MIN = 15
LOCK_MINUTES = 15

log = logging.getLogger("zenith")


# ---------------------------------------------------------------- senhas
def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(hash_: str, password: str) -> bool:
    return check_password_hash(hash_, password)


def password_problems(password: str, email: str = "") -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("Use pelo menos 10 caracteres.")
    if len(password) > 256:
        problems.append("A senha é longa demais.")
    if not re.search(r"[A-Za-zÀ-ÿ]", password) or not re.search(r"\d", password):
        problems.append("Combine letras e números.")
    if email and email.split("@")[0].lower() in password.lower() and len(email.split("@")[0]) >= 4:
        problems.append("Não use seu e-mail na senha.")
    return problems


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email or ""))


# ---------------------------------------------------------------- sessão
def login_user(user) -> None:
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["sv"] = user["session_version"]
    session["csrf"] = secrets.token_urlsafe(32)
    session["iat"] = now_iso()


def logout_user() -> None:
    session.clear()


def load_current_user():
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    row = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None or row["session_version"] != session.get("sv"):
        session.clear()
        return
    g.user = row


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("user") is None:
            if request.path.startswith("/api/"):
                abort(401)
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def current_user_id() -> int:
    if g.get("user") is None:
        abort(401)
    return int(g.user["id"])


# ---------------------------------------------------------------- CSRF
def csrf_token() -> str:
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf"] = tok
    return tok


def check_csrf() -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    if current_app.config.get("WTF_CSRF_DISABLED_FOR_TESTS"):
        return
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf", "")
    if not expected or not sent or not hmac.compare_digest(sent, expected):
        abort(400, description="Sessão expirada ou formulário inválido. Recarregue a página e tente novamente.")


# ---------------------------------------------------------------- força bruta
def _client_ip() -> str:
    return request.remote_addr or "desconhecido"


def too_many_attempts(email: str) -> bool:
    db = get_db()
    since = (datetime.now(timezone.utc) - timedelta(minutes=ATTEMPT_WINDOW_MIN)).replace(microsecond=0).isoformat()
    for key in (f"ip:{_client_ip()}", f"email:{email.lower()}"):
        n = db.execute("SELECT COUNT(*) FROM login_attempts WHERE key=? AND at>=?", (key, since)).fetchone()[0]
        limit = MAX_ATTEMPTS * 3 if key.startswith("ip:") else MAX_ATTEMPTS
        if n >= limit:
            return True
    return False


def register_failed_attempt(email: str) -> None:
    db = get_db()
    at = now_iso()
    db.execute("INSERT INTO login_attempts(key, at) VALUES (?,?)", (f"ip:{_client_ip()}", at))
    db.execute("INSERT INTO login_attempts(key, at) VALUES (?,?)", (f"email:{email.lower()}", at))
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    db.execute("DELETE FROM login_attempts WHERE at < ?", (old,))
    db.commit()


def clear_attempts(email: str) -> None:
    db = get_db()
    db.execute("DELETE FROM login_attempts WHERE key = ?", (f"email:{email.lower()}",))
    db.commit()


# ---------------------------------------------------------------- cabeçalhos
def apply_security_headers(resp):
    nonce = g.get("csp_nonce", "")
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'self'; style-src-attr 'unsafe-inline'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    resp.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if g.get("user") is not None or request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


class RedactingFilter(logging.Filter):
    """Remove valores monetários e e-mails de mensagens de log por precaução."""

    _money = re.compile(r"R?\$?\s?-?\d{1,3}(?:[.\s]\d{3})*,\d{2}")
    _email = re.compile(r"[^@\s]+@[^@\s]+")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = str(record.getMessage())
        msg = self._money.sub("[valor]", msg)
        msg = self._email.sub("[email]", msg)
        record.msg, record.args = msg, ()
        return True
