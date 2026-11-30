"""Filtros de template (formatação pt-BR)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from markupsafe import Markup

from .finance import categories as cat
from .money import format_brl, format_pct

TZ = ZoneInfo("America/Sao_Paulo")


def brl(cents, signed=False):
    return format_brl(cents, signed=signed)


def brdate(value):
    if not value:
        return "—"
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    s = str(value)
    if "T" in s:
        try:
            dt = datetime.fromisoformat(s).astimezone(TZ)
            return dt.strftime("%d/%m/%Y às %H:%M")
        except ValueError:
            pass
    return f"{s[8:10]}/{s[5:7]}/{s[:4]}" if len(s) >= 10 else s


def num(value, places=2):
    if value is None:
        return "—"
    v = Decimal(str(value)).quantize(Decimal(1).scaleb(-places))
    txt = f"{v:,.{places}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return txt.replace("-", "−")


def icon(name, cls=""):
    return Markup(f'<svg class="ic {cls}" aria-hidden="true"><use href="#i-{name}"></use></svg>')


def register_filters(app):
    app.jinja_env.filters.update(
        brl=brl, brdate=brdate, num=num, pct=lambda v, p=1, s=False: format_pct(v, p, s),
        catlabel=cat.label, catcolor=cat.color, caticon=cat.icon,
    )
    app.jinja_env.globals.update(icon=icon, CATEGORIES=cat.CATEGORIES)
