"""Cálculos financeiros verificáveis.

Todos os cálculos usam inteiros em centavos. Regras:
- Entradas: soma dos valores positivos que não são transferências próprias.
- Saídas: soma dos valores negativos que não são transferências próprias.
- Movimentações entre contas próprias e aplicações/resgates aparecem à parte.
- Saldo consolidado: só existe quando o documento informa saldo; nunca é estimado.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from ..db import get_db
from . import categories as cat
from .categories import merchant_key

MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
MONTHS_FULL = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def month_label(ym: str, full: bool = False) -> str:
    y, m = ym.split("-")
    return f"{(MONTHS_FULL if full else MONTHS)[int(m) - 1]}{' de ' if full else '/'}{y if full else y[2:]}"


@dataclass
class Period:
    start: date | None = None
    end: date | None = None

    def sql(self) -> tuple[str, list]:
        cond, args = [], []
        if self.start:
            cond.append("date >= ?")
            args.append(self.start.isoformat())
        if self.end:
            cond.append("date <= ?")
            args.append(self.end.isoformat())
        return (" AND " + " AND ".join(cond)) if cond else "", args


def load(user_id: int, period: Period | None = None, account_id: int | None = None) -> list[dict]:
    where, args = (period or Period()).sql()
    if account_id:
        where += " AND account_id = ?"
        args.append(account_id)
    rows = get_db().execute(
        f"""SELECT id, date, description_original, description_simple, amount_cents, balance_cents, category,
                   category_source, category_confidence, is_transfer, transfer_reason, account_id, document_id
            FROM transactions WHERE user_id=? AND status='confirmado' AND date IS NOT NULL
            AND amount_cents IS NOT NULL {where} ORDER BY date, id""",
        [user_id, *args],
    ).fetchall()
    return [dict(r) for r in rows]


def data_range(user_id: int) -> tuple[date | None, date | None]:
    r = get_db().execute(
        "SELECT MIN(date), MAX(date) FROM transactions WHERE user_id=? AND status='confirmado' AND date IS NOT NULL",
        (user_id,),
    ).fetchone()
    if not r or not r[0]:
        return None, None
    return date.fromisoformat(r[0]), date.fromisoformat(r[1])


@dataclass
class Totals:
    income: int = 0
    expenses: int = 0          # valor positivo (soma das saídas)
    transfers_in: int = 0      # todas as movimentações fora dos totais (contas próprias + investimentos)
    transfers_out: int = 0
    own_in: int = 0            # transferências entre contas próprias
    own_out: int = 0
    invest_in: int = 0         # resgates de investimentos
    invest_out: int = 0        # aplicações em investimentos
    count: int = 0

    @property
    def result(self) -> int:
        return self.income - self.expenses

    @property
    def invest_net(self) -> int:
        """Quanto foi, em termos líquidos, destinado a investimentos (aplicações − resgates)."""
        return self.invest_out - self.invest_in


def totals(txs: list[dict]) -> Totals:
    t = Totals()
    for x in txs:
        a = x["amount_cents"]
        t.count += 1
        if x["is_transfer"]:
            invest = x.get("category") == "investimentos"
            if a > 0:
                t.transfers_in += a
                if invest:
                    t.invest_in += a
                else:
                    t.own_in += a
            else:
                t.transfers_out += -a
                if invest:
                    t.invest_out += -a
                else:
                    t.own_out += -a
        elif a > 0:
            t.income += a
        else:
            t.expenses += -a
    return t


def by_month(txs: list[dict]) -> list[dict]:
    months: dict[str, Totals] = defaultdict(Totals)
    for x in txs:
        ym = x["date"][:7]
        months[ym]  # garante a chave
        sub = totals([x])
        m = months[ym]
        m.income += sub.income
        m.expenses += sub.expenses
        for campo in ("transfers_in", "transfers_out", "own_in", "own_out", "invest_in", "invest_out"):
            setattr(m, campo, getattr(m, campo) + getattr(sub, campo))
        m.count += 1
    if not months:
        return []
    # Preenche meses sem movimento entre o primeiro e o último.
    keys = sorted(months)
    y, m = map(int, keys[0].split("-"))
    ye, me = map(int, keys[-1].split("-"))
    out = []
    while (y, m) <= (ye, me):
        k = f"{y:04d}-{m:02d}"
        t = months.get(k, Totals())
        out.append({"month": k, "label": month_label(k), "income": t.income, "expenses": t.expenses, "result": t.result, "count": t.count})
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def by_category(txs: list[dict]) -> list[dict]:
    sums: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for x in txs:
        if x["is_transfer"] or x["amount_cents"] >= 0:
            continue
        k = x["category"] or "outros"
        sums[k] += -x["amount_cents"]
        counts[k] += 1
    total = sum(sums.values())
    out = []
    for k, v in sorted(sums.items(), key=lambda kv: -kv[1]):
        out.append({
            "key": k, "label": cat.label(k), "color": cat.color(k), "icon": cat.icon(k),
            "total": v, "count": counts[k], "share": (v * 1000 // total) / 10 if total else 0,
            "nature": cat.nature(k),
        })
    return out


def income_by_category(txs: list[dict]) -> list[dict]:
    """Entradas por categoria (sem transferências próprias nem resgates)."""
    sums: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for x in txs:
        if x["is_transfer"] or x["amount_cents"] <= 0:
            continue
        k = x["category"] or "outros"
        sums[k] += x["amount_cents"]
        counts[k] += 1
    total = sum(sums.values())
    return [{"key": k, "label": cat.label(k), "color": cat.color(k), "total": v, "count": counts[k],
             "share": (v * 1000 // total) / 10 if total else 0}
            for k, v in sorted(sums.items(), key=lambda kv: -kv[1])]


def top_expenses(txs: list[dict], n: int = 8) -> list[dict]:
    exp = [x for x in txs if x["amount_cents"] < 0 and not x["is_transfer"]]
    return sorted(exp, key=lambda x: x["amount_cents"])[:n]


def recurring(txs: list[dict]) -> list[dict]:
    """Despesas que se repetem em meses diferentes com valor parecido (±15%).

    É uma identificação por padrão: apresentada como "provável recorrência".
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for x in txs:
        if x["amount_cents"] >= 0 or x["is_transfer"]:
            continue
        k = merchant_key(x["description_original"])
        if len(k) >= 3:
            groups[k].append(x)
    out = []
    for k, items in groups.items():
        months = sorted({i["date"][:7] for i in items})
        if len(months) < 2:
            continue
        # Um lançamento representativo por mês (o de maior valor absoluto).
        per_month = {}
        for i in items:
            ym = i["date"][:7]
            if ym not in per_month or i["amount_cents"] < per_month[ym]["amount_cents"]:
                per_month[ym] = i
        vals = [-v["amount_cents"] for v in per_month.values()]
        med = statistics.median(vals)
        if med <= 0:
            continue
        similar = [v for v in vals if abs(v - med) <= med * 0.15]
        if len(similar) < 2:
            continue
        last = max(per_month.values(), key=lambda i: i["date"])
        days = sorted({int(i["date"][8:10]) for i in per_month.values()})
        out.append({
            "key": k,
            "name": last["description_simple"] or last["description_original"],
            "category": last["category"], "category_label": cat.label(last["category"]),
            "color": cat.color(last["category"]),
            "months": len(per_month), "month_list": sorted(per_month),
            "typical": int(med), "last_amount": -last["amount_cents"], "last_date": last["date"],
            "day_hint": days[len(days) // 2],
            "variation": (max(vals) - min(vals)),
        })
    out.sort(key=lambda r: -r["typical"])
    return out


def fixed_variable(txs: list[dict], recurring_rows: list[dict] | None = None) -> dict:
    """Estimativa: fixas = categorias de natureza fixa + despesas identificadas como recorrentes."""
    rec_keys = {r["key"] for r in (recurring_rows if recurring_rows is not None else recurring(txs))}
    fixed = variable = 0
    for x in txs:
        if x["amount_cents"] >= 0 or x["is_transfer"]:
            continue
        v = -x["amount_cents"]
        if cat.nature(x["category"]) == "fixa" or merchant_key(x["description_original"]) in rec_keys:
            fixed += v
        else:
            variable += v
    return {"fixed": fixed, "variable": variable}


def balance_series(user_id: int, txs: list[dict]) -> dict:
    """Evolução do saldo.

    Se as linhas trazem saldo informado pelo banco, usamos esses saldos (fonte: documento).
    Caso contrário, mostramos o resultado acumulado do período, deixando claro que não é saldo bancário.
    """
    by_acc: dict = defaultdict(list)
    for x in txs:
        if x["balance_cents"] is not None:
            by_acc[x["account_id"]].append(x)
    if by_acc:
        # Saldo informado por dia (última linha do dia), por conta; soma das contas com saldo conhecido.
        daily: dict[str, dict] = defaultdict(dict)
        for acc, items in by_acc.items():
            for i in items:
                daily[i["date"]][acc] = i["balance_cents"]
        days = sorted(daily)
        last: dict = {}
        points = []
        for d in days:
            last.update(daily[d])
            points.append({"date": d, "value": sum(last.values())})
        return {"kind": "saldo_informado", "points": points,
                "note": "Saldo informado pelo banco nas linhas do extrato."}
    acc = 0
    per_day: dict[str, int] = defaultdict(int)
    for x in txs:
        if not x["is_transfer"]:
            per_day[x["date"]] += x["amount_cents"]
    points = []
    for d in sorted(per_day):
        acc += per_day[d]
        points.append({"date": d, "value": acc})
    return {"kind": "resultado_acumulado", "points": points,
            "note": "O extrato não informa saldo por linha. Mostramos o resultado acumulado (entradas − saídas) no período."}


def consolidated_balance(user_id: int) -> dict:
    """Saldo mais recente informado por documento, por conta. Nunca estimado."""
    db = get_db()
    rows = db.execute(
        """SELECT d.account_id, d.statement_balance_cents AS bal, d.statement_balance_date AS bdate,
                  a.name AS account_name
           FROM documents d LEFT JOIN accounts a ON a.id=d.account_id
           WHERE d.user_id=? AND d.status='confirmado' AND d.statement_balance_cents IS NOT NULL
           ORDER BY d.statement_balance_date""",
        (user_id,),
    ).fetchall()
    latest: dict = {}
    for r in rows:
        key = r["account_id"] or f"doc-{r['bdate']}"
        if key not in latest or (r["bdate"] or "") >= (latest[key]["date"] or ""):
            latest[key] = {"account": r["account_name"] or "Conta sem identificação", "value": r["bal"], "date": r["bdate"]}
    accounts_total = db.execute("SELECT COUNT(*) FROM accounts WHERE user_id=?", (user_id,)).fetchone()[0]
    items = list(latest.values())
    return {
        "available": bool(items),
        "total": sum(i["value"] for i in items) if items else None,
        "items": items,
        "accounts_without_balance": max(0, accounts_total - len([k for k in latest if not str(k).startswith("doc-")])),
    }


def compare(cur: list[dict], prev: list[dict]) -> dict:
    a, b = totals(cur), totals(prev)

    def delta(x, y):
        return {"now": x, "before": y, "diff": x - y, "pct": ((x - y) * 1000 // y) / 10 if y else None}

    cats_now = {c["key"]: c["total"] for c in by_category(cur)}
    cats_before = {c["key"]: c["total"] for c in by_category(prev)}
    cats = []
    for k in sorted(set(cats_now) | set(cats_before), key=lambda k: -(cats_now.get(k, 0))):
        d = delta(cats_now.get(k, 0), cats_before.get(k, 0))
        d.update({"key": k, "label": cat.label(k), "color": cat.color(k)})
        cats.append(d)
    return {"income": delta(a.income, b.income), "expenses": delta(a.expenses, b.expenses),
            "result": delta(a.result, b.result), "categories": cats}


def alerts(txs: list[dict], months: list[dict], user_id: int) -> list[dict]:
    out = []
    exp = [-x["amount_cents"] for x in txs if x["amount_cents"] < 0 and not x["is_transfer"]]
    rec_keys = {r["key"] for r in recurring(txs)}
    if len(exp) >= 5:
        med = statistics.median(exp)
        for x in txs:
            v = -x["amount_cents"]
            # Despesas fixas (aluguel, escola...) e recorrentes não são "fora do padrão".
            if cat.nature(x["category"]) == "fixa" or merchant_key(x["description_original"]) in rec_keys:
                continue
            if x["amount_cents"] < 0 and not x["is_transfer"] and v >= max(med * 5, 30000):
                out.append({"level": "atencao", "icon": "alert", "title": "Gasto bem acima do seu padrão",
                            "text": f"{x['description_simple'] or x['description_original']} em {_br(x['date'])}: "
                                    f"valor cerca de {int(v // med) if med else '?'}× a mediana dos seus gastos.",
                            "tx_id": x["id"], "kind": "fato"})
        out = out[:3]
    if len(months) >= 2:
        last, prev = months[-1], months[-2]
        if last["expenses"] and prev["expenses"] and last["expenses"] > prev["expenses"] * 1.2:
            pct = (last["expenses"] - prev["expenses"]) * 100 // prev["expenses"]
            out.append({"level": "atencao", "icon": "up", "title": "Saídas subiram",
                        "text": f"Em {month_label(last['month'], True)} você gastou {pct}% a mais que em {month_label(prev['month'], True)}.",
                        "kind": "fato"})
    neg = [m for m in months if m["result"] < 0]
    if neg:
        m = neg[-1]
        out.append({"level": "alerta", "icon": "down", "title": "Mês com saídas maiores que entradas",
                    "text": f"Em {month_label(m['month'], True)} as saídas superaram as entradas.", "kind": "fato"})
    fees = sum(-x["amount_cents"] for x in txs if x["category"] == "impostos" and x["amount_cents"] < 0)
    if fees:
        out.append({"level": "info", "icon": "percent", "title": "Tarifas, juros e impostos",
                    "text": "Você pagou tarifas, juros ou impostos no período. Vale conferir se todos são esperados.",
                    "amount": fees, "kind": "fato"})
    db = get_db()
    dups = db.execute(
        "SELECT COUNT(*) FROM transactions WHERE user_id=? AND status='confirmado' AND duplicate_of IS NOT NULL", (user_id,)
    ).fetchone()[0]
    if dups:
        out.append({"level": "atencao", "icon": "copy", "title": "Possíveis duplicidades",
                    "text": f"{dups} lançamento(s) parecem repetidos. Revise no extrato.", "kind": "sugestao", "link": "dups"})
    low = sum(1 for x in txs if x["category_source"] == "sugestao" and (x["category_confidence"] or 0) < 0.5)
    if low:
        out.append({"level": "info", "icon": "tags", "title": "Categorias para revisar",
                    "text": f"{low} lançamento(s) têm categoria sugerida com baixa confiança.", "kind": "sugestao", "link": "lowconf"})
    return out


def _br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def organization_score(txs: list[dict], months: list[dict], fv: dict) -> list[dict]:
    """Indicadores simples e explicados (não é nota de crédito)."""
    t = totals(txs)
    out = []
    if t.income:
        savings = (t.income - t.expenses) * 1000 // t.income / 10
        out.append({"key": "poupanca", "label": "Quanto sobrou da renda", "value": savings, "unit": "%",
                    "explain": "Resultado do período dividido pelas entradas. Acima de 10% costuma indicar folga.",
                    "tone": "pos" if savings >= 10 else ("neu" if savings >= 0 else "neg")})
        fixed_share = fv["fixed"] * 1000 // t.income / 10
        out.append({"key": "fixas", "label": "Peso das despesas fixas na renda", "value": fixed_share, "unit": "%",
                    "explain": "Despesas fixas estimadas (moradia, assinaturas, educação, serviços e recorrentes) sobre as entradas.",
                    "tone": "pos" if fixed_share <= 50 else ("neu" if fixed_share <= 70 else "neg")})
    if months:
        positive = sum(1 for m in months if m["result"] >= 0)
        out.append({"key": "meses", "label": "Meses no azul", "value": positive, "unit": f" de {len(months)}",
                    "explain": "Meses em que as entradas cobriram as saídas.",
                    "tone": "pos" if positive == len(months) else ("neu" if positive else "neg")})
    cats = by_category(txs)
    other = next((c for c in cats if c["key"] == "outros"), None)
    if cats:
        share = other["share"] if other else 0
        out.append({"key": "classificado", "label": "Gastos com categoria definida", "value": round(100 - share, 1), "unit": "%",
                    "explain": "Quanto dos seus gastos já tem categoria diferente de \"Outros\".",
                    "tone": "pos" if share <= 10 else ("neu" if share <= 30 else "neg")})
    return out


def changes(months: list[dict], txs: list[dict]) -> list[dict]:
    """Variações relevantes por categoria entre os dois últimos meses com dados."""
    if len(months) < 2:
        return []
    last, prev = months[-1]["month"], months[-2]["month"]
    cur = [x for x in txs if x["date"].startswith(last)]
    old = [x for x in txs if x["date"].startswith(prev)]
    comp = compare(cur, old)
    out = []
    for c in comp["categories"]:
        if abs(c["diff"]) >= 5000 and (c["before"] == 0 or abs(c["diff"]) * 100 >= c["before"] * 25):
            out.append({**c, "month": last, "prev_month": prev})
    return out[:6]
