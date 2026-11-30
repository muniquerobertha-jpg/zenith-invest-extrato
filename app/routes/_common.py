"""Utilidades compartilhadas pelas rotas: período, conta e dados do painel."""
from __future__ import annotations

import calendar
import json
from datetime import date, timedelta

from flask import request
from markupsafe import Markup

from ..finance import analytics as an
from ..finance.analytics import MONTHS_FULL, Period

PRESETS = [("mes", "Último mês"), ("3m", "3 meses"), ("6m", "6 meses"), ("12m", "12 meses"), ("tudo", "Tudo")]


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def resolve_period(user_id: int, default: str = "tudo") -> dict:
    """Interpreta ?periodo=&inicio=&fim= em relação aos dados existentes (não à data de hoje)."""
    first, last = an.data_range(user_id)
    preset = request.args.get("periodo", default)
    start_s, end_s = request.args.get("inicio"), request.args.get("fim")
    if first is None:
        return {"period": Period(), "prev": None, "preset": preset, "label": "no período", "start": None, "end": None,
                "first": None, "last": None, "presets": PRESETS}
    start, end = first, last
    if start_s or end_s:
        preset = "personalizado"
        try:
            start = date.fromisoformat(start_s) if start_s else first
            end = date.fromisoformat(end_s) if end_s else last
        except ValueError:
            start, end = first, last
        if start > end:
            start, end = end, start
    elif preset in ("mes", "3m", "6m", "12m"):
        n = {"mes": 1, "3m": 3, "6m": 6, "12m": 12}[preset]
        end = date(last.year, last.month, calendar.monthrange(last.year, last.month)[1])
        start = _add_months(date(last.year, last.month, 1), -(n - 1))
    else:
        preset = "tudo"
    prev = None
    if preset in ("mes", "3m", "6m", "12m"):
        n = {"mes": 1, "3m": 3, "6m": 6, "12m": 12}[preset]
        pstart = _add_months(start, -n)
        pend = start - timedelta(days=1)
        prev = Period(pstart, pend)
    elif preset == "personalizado":
        length = (end - start).days + 1
        prev = Period(start - timedelta(days=length), start - timedelta(days=1))
    if preset == "mes":
        label = f"em {MONTHS_FULL[start.month - 1]} de {start.year}"
    else:
        label = f"de {start.strftime('%d/%m/%Y')} a {end.strftime('%d/%m/%Y')}"
    return {"period": Period(start, end), "prev": prev, "preset": preset, "label": label, "start": start, "end": end,
            "first": first, "last": last, "presets": PRESETS}


def json_script(data, element_id: str) -> Markup:
    """Embute dados JSON com segurança para os gráficos (não executável)."""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return Markup(f'<script type="application/json" id="{element_id}">{payload}</script>')
