from flask import Blueprint, Response, abort, render_template, request

from .. import reports as rp
from ..db import audit, get_db
from ..security import current_user_id, login_required
from ._common import resolve_period

bp = Blueprint("reports", __name__)


def _sources(uid: int, per: dict) -> list[dict]:
    p = per["period"]
    q = """SELECT DISTINCT d.original_name, d.format, d.method FROM documents d JOIN transactions t ON t.document_id=d.id
           WHERE d.user_id=? AND t.status='confirmado'"""
    args = [uid]
    if p.start:
        q += " AND t.date>=?"; args.append(p.start.isoformat())
    if p.end:
        q += " AND t.date<=?"; args.append(p.end.isoformat())
    return [dict(r) for r in get_db().execute(q, args).fetchall()]


@bp.get("/relatorios")
@login_required
def page():
    uid = current_user_id()
    per = resolve_period(uid, default="mes")
    return render_template("app/reports.html", reports=rp.REPORTS, per=per, sources=_sources(uid, per) if per["first"] else [],
                           active="relatorios")


@bp.get("/relatorios/<kind>.<fmt>")
@login_required
def generate(kind: str, fmt: str):
    if kind not in rp.REPORTS or fmt not in ("pdf", "csv"):
        abort(404)
    uid = current_user_id()
    per = resolve_period(uid, default="mes")
    if per["first"] is None:
        abort(400, description="Importe e confirme um extrato antes de gerar relatórios.")
    data = rp.build(kind, uid, per, _sources(uid, per))
    name = f"zenith-{kind}-{per['start'].isoformat()}_{per['end'].isoformat()}"
    audit(uid, f"relatorio_{kind}_{fmt}")
    if fmt == "csv":
        return Response(rp.to_csv(data), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename={name}.csv"})
    inline = request.args.get("ver") == "1"
    return Response(rp.to_pdf(data), mimetype="application/pdf",
                    headers={"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename={name}.pdf"})
