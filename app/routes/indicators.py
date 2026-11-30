from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import indicators as ind
from ..finance import analytics as an
from ._common import json_script

bp = Blueprint("indicators", __name__)


@bp.get("/indicadores")
def page():
    """Página pública: indicadores não são dados pessoais. O impacto pessoal só aparece logado."""
    items = ind.all_indicators()
    by = {i["key"]: i for i in items}
    personal = None
    ipca = by.get("ipca", {})
    selic = by.get("selic", {})
    real = ind.real_rate(selic.get("headline"), ipca.get("acc12"))
    if g.get("user"):
        months = an.by_month(an.load(g.user["id"]))
        recent = months[-3:]
        if recent:
            avg = sum(m["expenses"] for m in recent) // len(recent)
            personal = {"avg": avg, "n": len(recent), "pp": ind.purchasing_power(avg, ipca.get("acc12"))}
    charts = {i["key"]: {"name": i["name"], "unit": i.get("headline_unit"), "points": i.get("chart", [])} for i in items}
    return render_template("app/indicators.html", items=items, by=by, personal=personal, real=real, source=ind.SOURCE,
                           charts=json_script(charts, "chart-data"), active="indicadores")


@bp.post("/indicadores/atualizar")
def refresh():
    if not g.get("user"):
        return redirect(url_for("indicators.page"))
    ind.all_indicators(force=True)
    flash("Consulta ao Banco Central refeita.", "ok")
    return redirect(url_for("indicators.page"))
