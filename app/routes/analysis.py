from flask import Blueprint, render_template, request

from ..finance import analytics as an
from ..finance.analytics import Period, month_label
from ..security import current_user_id, login_required
from ._common import json_script, resolve_period

bp = Blueprint("analysis", __name__)


def _month_period(ym: str) -> Period:
    import calendar
    from datetime import date

    y, m = map(int, ym.split("-"))
    return Period(date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]))


@bp.get("/analise")
@login_required
def analysis():
    uid = current_user_id()
    per = resolve_period(uid)
    if per["first"] is None:
        return render_template("app/needs_data.html", title="Análise financeira", active="analise")
    txs = an.load(uid, per["period"])
    months = an.by_month(txs)
    rec = an.recurring(an.load(uid))
    fv = an.fixed_variable(txs, rec)
    cats = an.by_category(txs)
    income_cats = an.income_by_category(txs)
    t = an.totals(txs)
    indicators = an.organization_score(txs, months, fv)
    changes = an.changes(months, txs)
    charts = {"months": months, "cats": [{"label": c["label"], "value": c["total"], "color": c["color"]} for c in cats],
              "fv": fv}
    avg_exp = (sum(m["expenses"] for m in months) // len(months)) if months else 0
    avg_inc = (sum(m["income"] for m in months) // len(months)) if months else 0
    return render_template("app/analysis.html", per=per, months=months, rec=rec, fv=fv, cats=cats, t=t,
                           indicators=indicators, changes=changes, income_cats=income_cats, top=an.top_expenses(txs, 10), avg_exp=avg_exp,
                           avg_inc=avg_inc, charts=json_script(charts, "chart-data"), month_label=month_label,
                           active="analise")


@bp.get("/graficos")
@login_required
def charts():
    uid = current_user_id()
    per = resolve_period(uid)
    if per["first"] is None:
        return render_template("app/needs_data.html", title="Gráficos e comparativos", active="graficos")
    all_months = an.by_month(an.load(uid))
    keys = [m["month"] for m in all_months]
    a = request.args.get("mes_a") if request.args.get("mes_a") in keys else (keys[-1] if keys else None)
    b = request.args.get("mes_b") if request.args.get("mes_b") in keys else (keys[-2] if len(keys) > 1 else None)
    comp = None
    if a and b:
        comp = an.compare(an.load(uid, _month_period(a)), an.load(uid, _month_period(b)))
    txs = an.load(uid, per["period"])
    months = an.by_month(txs)
    rec = an.recurring(an.load(uid))
    data = {
        "months": months,
        "cats": [{"label": c["label"], "value": c["total"], "color": c["color"]} for c in an.by_category(txs)],
        "series": an.balance_series(uid, txs),
        "rec": [{"label": r["name"], "value": r["typical"], "color": r["color"]} for r in rec[:10]],
        "comp": ({"a": month_label(a), "b": month_label(b),
                  "rows": [{"label": c["label"], "a": c["now"], "b": c["before"], "color": c["color"]} for c in comp["categories"]]}
                 if comp else None),
    }
    return render_template("app/charts.html", per=per, series=data["series"], months_all=all_months, mes_a=a, mes_b=b, comp=comp,
                           charts=json_script(data, "chart-data"), month_label=month_label, rec=rec, active="graficos")
