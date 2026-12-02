"""Resumo em linguagem simples, gerado a partir dos números calculados.

Cada frase vem de um cálculo verificável. Hipóteses são marcadas como tal.
"""
from __future__ import annotations

from ..money import format_brl
from . import categories as cat
from .analytics import month_label


def summary(t, cats: list[dict], months: list[dict], rec: list[dict], balance: dict, period_label: str,
            comparison: dict | None = None, series: dict | None = None, n_alerts: int = 0) -> list[dict]:
    """Lista de frases: {"text", "kind": fato|hipotese|limite}."""
    out: list[dict] = []
    if t.count == 0:
        return [{"text": "Ainda não há movimentações confirmadas neste período.", "kind": "limite"}]
    out.append({"kind": "fato", "text": (
        f"{period_label[0].upper() + period_label[1:]}, entraram {format_brl(t.income)} e saíram {format_brl(t.expenses)} "
        f"(sem contar transferências entre suas contas e aplicações)."
    )})
    if t.result >= 0:
        out.append({"kind": "fato", "text": f"Sobraram {format_brl(t.result)}: suas entradas cobriram as saídas."})
    else:
        out.append({"kind": "fato", "text": f"Faltaram {format_brl(-t.result)}: você gastou mais do que recebeu."})
    if cats:
        top = cats[0]
        out.append({"kind": "fato", "text": (
            f"O maior destino do seu dinheiro foi {top['label']}: {format_brl(top['total'])}, "
            f"{str(top['share']).replace('.', ',')}% das saídas."
        )})
        if len(cats) >= 3:
            names = ", ".join(c["label"] for c in cats[1:3])
            out.append({"kind": "fato", "text": f"Depois vêm {names}."})
    if rec:
        total = sum(r["typical"] for r in rec)
        out.append({"kind": "hipotese", "text": (
            f"Identificamos {len(rec)} gasto(s) que parecem se repetir todo mês, somando cerca de {format_brl(total)} por mês. "
            "Confira se ainda fazem sentido para você."
        )})
    if len(months) >= 2:
        a, b = months[-1], months[-2]
        if b["expenses"]:
            diff = a["expenses"] - b["expenses"]
            word = "a mais" if diff > 0 else "a menos"
            out.append({"kind": "fato", "text": (
                f"Em {month_label(a['month'], True)} você gastou {format_brl(abs(diff))} {word} do que em {month_label(b['month'], True)}."
            )})
    if comparison:
        subiram = [c for c in comparison["categories"] if c["diff"] > 0 and c["before"] > 0]
        cairam = [c for c in comparison["categories"] if c["diff"] < 0]
        if subiram:
            c = max(subiram, key=lambda c: c["diff"])
            out.append({"kind": "fato", "text": (
                f"Em relação ao período anterior, a despesa que mais aumentou foi {c['label']}: "
                f"de {format_brl(c['before'])} para {format_brl(c['now'])}."
            )})
        if cairam:
            c = min(cairam, key=lambda c: c["diff"])
            out.append({"kind": "fato", "text": (
                f"A que mais diminuiu foi {c['label']}: de {format_brl(c['before'])} para {format_brl(c['now'])}."
            )})
    if t.invest_out or t.invest_in:
        texto = f"Você aplicou {format_brl(t.invest_out)} em investimentos"
        if t.invest_in:
            texto += f" e resgatou {format_brl(t.invest_in)}"
        out.append({"kind": "fato", "text": texto + ". Isso não conta como gasto: é dinheiro guardado ou retirado de aplicações."})
    if t.own_in or t.own_out:
        out.append({"kind": "fato", "text": (
            f"Transferências entre suas próprias contas (saíram {format_brl(t.own_out)} e entraram {format_brl(t.own_in)}) "
            "ficam fora das entradas e saídas, porque não são ganho nem consumo."
        )})
    if series and series.get("kind") == "saldo_informado" and len(series.get("points", [])) >= 2:
        p0, p1 = series["points"][0], series["points"][-1]
        out.append({"kind": "fato", "text": (
            f"Pelo saldo informado nos extratos, sua conta foi de {format_brl(p0['value'])} em "
            f"{p0['date'][8:10]}/{p0['date'][5:7]} para {format_brl(p1['value'])} em {p1['date'][8:10]}/{p1['date'][5:7]}."
        )})
    if n_alerts:
        out.append({"kind": "fato", "text": f"{n_alerts} ponto(s) merecem sua atenção: veja a lista de alertas."})
    if balance.get("available"):
        out.append({"kind": "fato", "text": f"Saldo mais recente informado nos extratos: {format_brl(balance['total'])}."})
    else:
        out.append({"kind": "limite", "text": "Os extratos enviados não informam saldo, por isso não mostramos saldo bancário."})
    return out


def explain_transaction(tx: dict) -> list[dict]:
    """Explicação de um lançamento, separando fato de sugestão."""
    out = []
    a = tx["amount_cents"]
    if a is not None:
        out.append({"kind": "fato", "text": (
            f"{'Entrada' if a > 0 else 'Saída'} de {format_brl(abs(a))}"
            + (f" em {tx['date'][8:10]}/{tx['date'][5:7]}/{tx['date'][:4]}" if tx.get("date") else "") + "."
        )})
    out.append({"kind": "fato", "text": f"No extrato do banco aparece como: “{tx['description_original']}”."})
    if tx.get("description_simple") and tx["description_simple"] != tx["description_original"]:
        out.append({"kind": "sugestao", "text": f"Em palavras simples: {tx['description_simple']}."})
    src = tx.get("category_source")
    label = cat.label(tx.get("category"))
    if src == "usuario":
        out.append({"kind": "fato", "text": f"Categoria definida por você: {label}."})
    elif src == "regra":
        out.append({"kind": "fato", "text": f"Categoria {label}, aplicada por uma regra que você criou."})
    else:
        conf = int(round((tx.get("category_confidence") or 0) * 100))
        out.append({"kind": "sugestao", "text": f"Categoria sugerida automaticamente: {label} (confiança de {conf}%). Você pode corrigir."})
    if tx.get("is_transfer"):
        out.append({"kind": "sugestao", "text": (tx.get("transfer_reason") or "Marcado como transferência.")
                    + " Por isso não conta como gasto nem como ganho."})
    return out
