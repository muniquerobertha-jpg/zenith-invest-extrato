"""Relatórios em CSV e PDF.

Os relatórios trazem identificação do período, data de geração e origem das
informações (documentos importados), e usam os mesmos cálculos do painel.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..finance import analytics as an
from ..finance import categories as cat
from ..money import format_brl

FONT_DIR = Path(__file__).parent / "fonts"
TZ = ZoneInfo("America/Sao_Paulo")

REPORTS = {
    "mensal": ("Resumo financeiro mensal", "Entradas, saídas, resultado e destaques de cada mês."),
    "entradas_saidas": ("Entradas e saídas", "Todas as entradas e saídas do período, separadas."),
    "categorias": ("Despesas por categoria", "Quanto foi para cada categoria e o peso de cada uma."),
    "comparativo": ("Comparativo entre períodos", "Período escolhido comparado ao período anterior de mesmo tamanho."),
    "recorrentes": ("Despesas recorrentes", "Gastos que se repetem mês a mês, com valor típico."),
    "historico": ("Histórico de movimentações", "Lista completa de lançamentos, com descrição original."),
}


def _br(iso: str | None) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else ""


def _dec(cents: int | None) -> str:
    """Valor para CSV: decimal com vírgula, sem símbolo (abre certo no Excel em pt-BR)."""
    if cents is None:
        return ""
    sign = "-" if cents < 0 else ""
    r, c = divmod(abs(cents), 100)
    return f"{sign}{r},{c:02d}"


def _csv(rows: list[list]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for r in rows:
        w.writerow([_safe_cell(v) for v in r])
    return "﻿" + buf.getvalue()


def _safe_cell(v):
    """Evita injeção de fórmula ao abrir o CSV em planilhas."""
    s = "" if v is None else str(v)
    if s and s[0] in "=+@\t\r" and not _looks_number(s):
        return "'" + s
    if s.startswith("-") and not _looks_number(s):
        return "'" + s
    return s


def _looks_number(s: str) -> bool:
    import re

    return bool(re.fullmatch(r"-?\d+(,\d+)?", s))


def transactions_csv(rows: list[dict]) -> str:
    out = [["Data", "Descrição original", "Descrição simplificada", "Valor (R$)", "Tipo", "Categoria",
            "Origem da categoria", "Transferência própria", "Conta", "Documento de origem", "Observações"]]
    for r in rows:
        a = r.get("amount_cents")
        kind = "Transferência" if r.get("is_transfer") else ("Entrada" if (a or 0) > 0 else "Saída")
        out.append([_br(r.get("date")), r.get("description_original"), r.get("description_simple"), _dec(a), kind,
                    cat.label(r.get("category")), {"usuario": "definida por você", "regra": "regra sua"}.get(r.get("category_source"), "sugestão automática"),
                    "sim" if r.get("is_transfer") else "não", r.get("account_name") or "", r.get("doc_name") or "", r.get("notes") or ""])
    return _csv(out)


def build(kind: str, uid: int, per: dict, sources: list[dict]) -> dict:
    """Calcula os dados do relatório (usados tanto no CSV quanto no PDF)."""
    txs = an.load(uid, per["period"])
    t = an.totals(txs)
    data = {"kind": kind, "title": REPORTS[kind][0], "label": per["label"], "t": t, "sources": sources,
            "generated": datetime.now(TZ).strftime("%d/%m/%Y às %H:%M"), "txs": txs}
    if kind == "mensal":
        data["months"] = an.by_month(txs)
        data["cats"] = an.by_category(txs)
    elif kind == "categorias":
        data["cats"] = an.by_category(txs)
    elif kind == "comparativo":
        prev = an.load(uid, per["prev"]) if per.get("prev") else []
        data["comp"] = an.compare(txs, prev) if per.get("prev") else None
        if per.get("prev"):
            data["prev_label"] = f"{per['prev'].start.strftime('%d/%m/%Y')} a {per['prev'].end.strftime('%d/%m/%Y')}"
    elif kind == "recorrentes":
        data["rec"] = an.recurring(an.load(uid))
    return data


def to_csv(d: dict) -> str:
    k = d["kind"]
    head = [[f"Zenith Invest — {d['title']}"], [f"Período: {d['label']}"], [f"Gerado em {d['generated']}"],
            ["Origem: " + ", ".join(s["original_name"] for s in d["sources"]) if d["sources"] else "Origem: nenhum documento"], []]
    t = d["t"]
    if k == "mensal":
        rows = [["Mês", "Entradas (R$)", "Saídas (R$)", "Resultado (R$)", "Lançamentos"]]
        rows += [[m["label"], _dec(m["income"]), _dec(m["expenses"]), _dec(m["result"]), m["count"]] for m in d["months"]]
        rows += [["Total", _dec(t.income), _dec(t.expenses), _dec(t.result), t.count]]
    elif k == "entradas_saidas":
        rows = [["Data", "Descrição", "Tipo", "Categoria", "Valor (R$)"]]
        for x in d["txs"]:
            if x["is_transfer"]:
                continue
            rows.append([_br(x["date"]), x["description_original"], "Entrada" if x["amount_cents"] > 0 else "Saída",
                         cat.label(x["category"]), _dec(x["amount_cents"])])
        rows += [[], ["Total de entradas", "", "", "", _dec(t.income)], ["Total de saídas", "", "", "", _dec(-t.expenses)],
                 ["Resultado", "", "", "", _dec(t.result)]]
    elif k == "categorias":
        rows = [["Categoria", "Total (R$)", "Participação (%)", "Lançamentos"]]
        rows += [[c["label"], _dec(c["total"]), str(c["share"]).replace(".", ","), c["count"]] for c in d["cats"]]
    elif k == "comparativo":
        c = d["comp"]
        if not c:
            rows = [["Escolha um período com período anterior equivalente (ex.: último mês, 3 meses)."]]
        else:
            rows = [["Item", "Período atual (R$)", f"Período anterior {d.get('prev_label', '')} (R$)", "Diferença (R$)", "Variação (%)"]]
            for name, key in (("Entradas", "income"), ("Saídas", "expenses"), ("Resultado", "result")):
                v = c[key]
                rows.append([name, _dec(v["now"]), _dec(v["before"]), _dec(v["diff"]), "" if v["pct"] is None else str(v["pct"]).replace(".", ",")])
            rows.append([])
            rows.append(["Categoria", "Atual (R$)", "Anterior (R$)", "Diferença (R$)", "Variação (%)"])
            for x in c["categories"]:
                rows.append([x["label"], _dec(x["now"]), _dec(x["before"]), _dec(x["diff"]), "" if x["pct"] is None else str(x["pct"]).replace(".", ",")])
    elif k == "recorrentes":
        rows = [["Gasto", "Categoria", "Meses em que apareceu", "Valor típico (R$)", "Último valor (R$)", "Última data"]]
        rows += [[r["name"], r["category_label"], r["months"], _dec(r["typical"]), _dec(r["last_amount"]), _br(r["last_date"])] for r in d["rec"]]
        rows += [[], ["Recorrência identificada por padrão (mesma descrição em meses diferentes, valor ±15%). Confira."]]
    else:
        return transactions_csv(d["txs"])
    return _csv(head + rows)


# ---------------------------------------------------------------- PDF
def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "DM" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("DM", str(FONT_DIR / "DMSans-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("DM-Bold", str(FONT_DIR / "DMSans-Bold.ttf")))
        pdfmetrics.registerFont(TTFont("DM-Medium", str(FONT_DIR / "DMSans-Medium.ttf")))
        from reportlab.lib.fonts import addMapping

        addMapping("DM", 0, 0, "DM")
        addMapping("DM", 1, 0, "DM-Bold")


INK = "#0F1424"
MUTED = "#5B6478"
ACCENT = "#5B5BF0"
POS = "#0E9F6E"
NEG = "#D64545"


def to_pdf(d: dict) -> bytes:
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    _fonts()
    buf = io.BytesIO()
    W, H = A4
    st = {
        "h1": ParagraphStyle("h1", fontName="DM-Bold", fontSize=20, leading=24, textColor=colors.HexColor(INK)),
        "h2": ParagraphStyle("h2", fontName="DM-Bold", fontSize=12.5, leading=16, textColor=colors.HexColor(INK), spaceBefore=10, spaceAfter=6),
        "p": ParagraphStyle("p", fontName="DM", fontSize=10, leading=14, textColor=colors.HexColor(INK), alignment=TA_LEFT),
        "muted": ParagraphStyle("m", fontName="DM", fontSize=8.5, leading=12, textColor=colors.HexColor(MUTED)),
        "cell": ParagraphStyle("c", fontName="DM", fontSize=8.5, leading=11, textColor=colors.HexColor(INK)),
    }

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor(INK))
        canvas.rect(0, H - 14 * mm, W, 14 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("DM-Bold", 11)
        canvas.drawString(18 * mm, H - 9 * mm, "Zenith Invest")
        canvas.setFont("DM", 8.5)
        canvas.drawRightString(W - 18 * mm, H - 9 * mm, d["title"])
        canvas.setFillColor(colors.HexColor(MUTED))
        canvas.setFont("DM", 7.5)
        canvas.drawString(18 * mm, 10 * mm, f"Gerado em {d['generated']} · Dados calculados a partir dos extratos que você importou.")
        canvas.drawRightString(W - 18 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=24 * mm, bottomMargin=18 * mm,
                            title=f"Zenith Invest — {d['title']}", author="Zenith Invest")
    story = [Paragraph(d["title"], st["h1"]), Spacer(1, 3),
             Paragraph(f"Período: {d['label'][0].upper() + d['label'][1:]}", st["p"]), Spacer(1, 8)]
    t = d["t"]

    def kpis():
        cells = [[Paragraph("<font color='%s'>ENTRADAS</font><br/><font name='DM-Bold' size='13'>%s</font>" % (MUTED, format_brl(t.income)), st["p"]),
                  Paragraph("<font color='%s'>SAÍDAS</font><br/><font name='DM-Bold' size='13'>%s</font>" % (MUTED, format_brl(t.expenses)), st["p"]),
                  Paragraph("<font color='%s'>RESULTADO</font><br/><font name='DM-Bold' size='13' color='%s'>%s</font>" % (
                      MUTED, POS if t.result >= 0 else NEG, format_brl(t.result)), st["p"])]]
        tb = Table(cells, colWidths=[(W - 36 * mm) / 3] * 3)
        tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3F4FA")),
                                ("BOX", (0, 0), (-1, -1), 0, colors.white), ("LINEAFTER", (0, 0), (1, 0), 2, colors.white),
                                ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                                ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
        return tb

    def table(header, rows, widths, align_right=()):
        data = [[Paragraph(f"<font name='DM-Bold'>{h}</font>", st["cell"]) for h in header]]
        for r in rows:
            data.append([Paragraph(_esc(str(c)), st["cell"]) for c in r])
        tb = Table(data, colWidths=widths, repeatRows=1)
        style = [("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(INK)),
                 ("LINEBELOW", (0, 1), (-1, -1), 0.25, colors.HexColor("#DADDE8")),
                 ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
        for col in align_right:
            style.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
        tb.setStyle(TableStyle(style))
        return tb

    def rp(x):  # alinhado à direita via parágrafo
        return x

    usable = W - 36 * mm
    k = d["kind"]
    if k in ("mensal", "entradas_saidas", "categorias", "historico"):
        story += [kpis(), Spacer(1, 10)]
    if k == "mensal":
        months = d["months"]
        if months:
            dr = Drawing(usable, 150)
            bc = VerticalBarChart()
            bc.x, bc.y, bc.width, bc.height = 30, 20, usable - 40, 115
            bc.data = [[m["income"] / 100 for m in months], [m["expenses"] / 100 for m in months]]
            bc.categoryAxis.categoryNames = [m["label"] for m in months]
            bc.categoryAxis.labels.fontName = "DM"
            bc.categoryAxis.labels.fontSize = 7
            bc.valueAxis.labels.fontName = "DM"
            bc.valueAxis.labels.fontSize = 7
            bc.valueAxis.valueMin = 0
            bc.valueAxis.labelTextFormat = lambda v: f"{int(v):,}".replace(",", ".")
            bc.bars[0].fillColor = colors.HexColor(POS)
            bc.bars[1].fillColor = colors.HexColor(NEG)
            bc.bars.strokeColor = None
            bc.groupSpacing = 8
            dr.add(bc)
            dr.add(String(30, 140, "Entradas (verde) e saídas (vermelho) por mês, em R$", fontName="DM", fontSize=8, fillColor=colors.HexColor(MUTED)))
            story += [dr, Spacer(1, 6)]
        story.append(Paragraph("Mês a mês", st["h2"]))
        story.append(table(["Mês", "Entradas", "Saídas", "Resultado", "Lançam."],
                           [[m["label"], format_brl(m["income"]), format_brl(m["expenses"]), format_brl(m["result"]), m["count"]] for m in months]
                           + [["Total", format_brl(t.income), format_brl(t.expenses), format_brl(t.result), t.count]],
                           [usable * 0.2, usable * 0.22, usable * 0.22, usable * 0.22, usable * 0.14], (1, 2, 3, 4)))
        if d["cats"]:
            story.append(Paragraph("Principais destinos do dinheiro", st["h2"]))
            story.append(table(["Categoria", "Total", "Participação"],
                               [[c["label"], format_brl(c["total"]), f"{str(c['share']).replace('.', ',')}%"] for c in d["cats"][:8]],
                               [usable * 0.5, usable * 0.3, usable * 0.2], (1, 2)))
    elif k == "categorias":
        story.append(Paragraph("Despesas por categoria", st["h2"]))
        rows = []
        for c in d["cats"]:
            rows.append([c["label"], format_brl(c["total"]), f"{str(c['share']).replace('.', ',')}%", c["count"]])
        story.append(table(["Categoria", "Total", "Participação", "Lançam."], rows,
                           [usable * 0.45, usable * 0.25, usable * 0.17, usable * 0.13], (1, 2, 3)))
        story.append(Spacer(1, 6))
        story.append(Paragraph("Transferências entre suas contas e aplicações/resgates não entram nesta soma.", st["muted"]))
    elif k == "entradas_saidas":
        ins = [x for x in d["txs"] if x["amount_cents"] > 0 and not x["is_transfer"]]
        outs = [x for x in d["txs"] if x["amount_cents"] < 0 and not x["is_transfer"]]
        for title, items in (("Entradas", ins), ("Saídas", outs)):
            story.append(Paragraph(f"{title} ({len(items)})", st["h2"]))
            story.append(table(["Data", "Descrição", "Categoria", "Valor"],
                               [[_br(x["date"]), x["description_original"], cat.label(x["category"]), format_brl(x["amount_cents"])] for x in items],
                               [usable * 0.13, usable * 0.5, usable * 0.17, usable * 0.2], (3,)))
    elif k == "comparativo":
        c = d["comp"]
        if not c:
            story.append(Paragraph("Para comparar, escolha um período com período anterior equivalente (ex.: último mês, 3 meses).", st["p"]))
        else:
            story.append(Paragraph(f"Comparado com {d.get('prev_label', 'o período anterior')}", st["h2"]))

            def pct(v):
                return "—" if v["pct"] is None else f"{v['pct']:+.1f}%".replace(".", ",")

            story.append(table(["Item", "Atual", "Anterior", "Diferença", "Variação"],
                               [[n, format_brl(c[key]["now"]), format_brl(c[key]["before"]), format_brl(c[key]["diff"], signed=True), pct(c[key])]
                                for n, key in (("Entradas", "income"), ("Saídas", "expenses"), ("Resultado", "result"))],
                               [usable * 0.2] * 5, (1, 2, 3, 4)))
            story.append(Paragraph("Por categoria", st["h2"]))
            story.append(table(["Categoria", "Atual", "Anterior", "Diferença", "Variação"],
                               [[x["label"], format_brl(x["now"]), format_brl(x["before"]), format_brl(x["diff"], signed=True), pct(x)] for x in c["categories"]],
                               [usable * 0.24, usable * 0.19, usable * 0.19, usable * 0.2, usable * 0.18], (1, 2, 3, 4)))
    elif k == "recorrentes":
        rec = d["rec"]
        total = sum(r["typical"] for r in rec)
        story.append(Paragraph(f"{len(rec)} gasto(s) recorrente(s) identificados, somando cerca de <b>{format_brl(total)}</b> por mês.", st["p"]))
        story.append(Spacer(1, 6))
        story.append(table(["Gasto", "Categoria", "Meses", "Valor típico", "Último"],
                           [[r["name"], r["category_label"], r["months"], format_brl(r["typical"]), _br(r["last_date"])] for r in rec],
                           [usable * 0.36, usable * 0.2, usable * 0.1, usable * 0.18, usable * 0.16], (2, 3)))
        story.append(Spacer(1, 6))
        story.append(Paragraph("Identificação por padrão: mesma descrição em meses diferentes com valor parecido (±15%). É uma sugestão; confira.", st["muted"]))
    else:
        story.append(Paragraph(f"{len(d['txs'])} lançamento(s)", st["h2"]))
        story.append(table(["Data", "Descrição original", "Categoria", "Valor"],
                           [[_br(x["date"]), x["description_original"], cat.label(x["category"]) + (" · transf." if x["is_transfer"] else ""),
                             format_brl(x["amount_cents"])] for x in d["txs"]],
                           [usable * 0.13, usable * 0.5, usable * 0.17, usable * 0.2], (3,)))

    src = d["sources"]
    story.append(Spacer(1, 12))
    story.append(KeepTogether([
        Paragraph("Origem das informações", st["h2"]),
        Paragraph(("Documentos importados e confirmados por você: " + "; ".join(
            f"{_esc(s['original_name'])} ({s['format']}, lido por {s['method']})" for s in src)) if src else "Nenhum documento confirmado.", st["muted"]),
        Spacer(1, 4),
        Paragraph("Entradas e saídas não incluem transferências entre suas próprias contas nem aplicações/resgates. "
                  "Categorias marcadas como sugestão foram classificadas automaticamente e podem ser corrigidas no app. "
                  "Este relatório não é um documento bancário oficial.", st["muted"]),
    ]))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
