from flask import Blueprint, g, redirect, render_template, url_for

bp = Blueprint("public", __name__)


@bp.get("/")
def home():
    return render_template("public/home.html")


@bp.get("/ajuda")
def help_page():
    return render_template("public/help.html", active="ajuda")


@bp.get("/privacidade")
def privacy():
    return render_template("public/privacy.html")


@bp.get("/termos")
def terms():
    return render_template("public/terms.html")


@bp.get("/saude")
def health():
    return {"status": "ok"}


@bp.get("/comecar")
def start():
    return redirect(url_for("app_pages.dashboard") if g.get("user") else url_for("auth.register"))
