"""Indicadores econômicos do Banco Central do Brasil (SGS — dados abertos, licença ODbL).

- Consulta pública documentada: https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados
- Respeita os limites do serviço (filtro de datas obrigatório, janela ≤ 10 anos).
- Resultados ficam em cache no servidor; o painel informa a data do último valor divulgado.
- Nada é apresentado como "tempo real": são séries oficiais diárias ou mensais.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import requests
from flask import current_app

from ..db import get_db, now_iso

log = logging.getLogger("zenith")

SERIES = {
    "selic": {
        "code": 432, "name": "Selic (meta)", "unit": "% ao ano", "periodicity": "definida pelo Copom; série diária",
        "window_days": 730, "kind": "taxa",
        "what": "É a taxa básica de juros da economia, decidida pelo Copom do Banco Central.",
        "daily_life": "Quando a Selic sobe, empréstimos, financiamentos e o rotativo do cartão tendem a ficar mais caros, "
                      "e aplicações de renda fixa tendem a render mais. Quando cai, acontece o contrário.",
        "limits": "É a meta anunciada, não a taxa exata que você paga ou recebe no banco.",
    },
    "cdi": {
        "code": 12, "name": "CDI", "unit": "% ao dia (convertido para % ao ano)", "periodicity": "diária (dias úteis)",
        "window_days": 400, "kind": "taxa_diaria",
        "what": "É a taxa média dos empréstimos entre bancos por um dia. Anda muito perto da Selic.",
        "daily_life": "Muitos investimentos (CDB, conta remunerada) rendem um percentual do CDI. \"100% do CDI\" significa acompanhar essa taxa.",
        "limits": "Convertemos a taxa diária para anual com 252 dias úteis: ((1 + taxa diária)^252 − 1). Não inclui impostos nem taxas.",
    },
    "ipca": {
        "code": 433, "name": "IPCA (inflação oficial)", "unit": "% ao mês", "periodicity": "mensal (IBGE, divulgado no mês seguinte)",
        "window_days": 800, "kind": "mensal",
        "what": "Mede quanto os preços de produtos e serviços subiram para as famílias. É a inflação oficial do Brasil.",
        "daily_life": "Se a inflação em 12 meses foi de 5%, você precisa de cerca de 5% a mais de dinheiro para comprar as mesmas coisas.",
        "limits": "É uma média nacional; a sua inflação pessoal depende do que você consome. O acumulado em 12 meses é calculado pelo Zenith multiplicando as variações mensais.",
    },
    "igpm": {
        "code": 189, "name": "IGP-M", "unit": "% ao mês", "periodicity": "mensal (FGV)",
        "window_days": 800, "kind": "mensal",
        "what": "Índice de preços da FGV que pesa bastante preços no atacado e de matérias-primas.",
        "daily_life": "É muito usado para reajustar contratos de aluguel. Se o seu contrato usa IGP-M, este número afeta o reajuste anual.",
        "limits": "Pode variar bem diferente do IPCA. O acumulado em 12 meses é calculado pelo Zenith a partir das variações mensais.",
    },
    "dolar": {
        "code": 1, "name": "Dólar (venda)", "unit": "R$ por US$", "periodicity": "diária (dias úteis)",
        "window_days": 400, "kind": "cambio",
        "what": "Taxa de câmbio de referência do dólar americano, divulgada pelo Banco Central.",
        "daily_life": "Afeta compras internacionais, viagens, assinaturas cobradas em dólar e o preço de produtos importados e combustíveis.",
        "limits": "É taxa de referência de fechamento do dia, não a cotação que sua casa de câmbio ou cartão vai cobrar (há spread e IOF).",
    },
    "euro": {
        "code": 21619, "name": "Euro (venda)", "unit": "R$ por €", "periodicity": "diária (dias úteis)",
        "window_days": 400, "kind": "cambio",
        "what": "Taxa de câmbio de referência do euro, divulgada pelo Banco Central.",
        "daily_life": "Afeta viagens à Europa e compras em euro.",
        "limits": "Taxa de referência de fechamento, não a cotação de varejo.",
    },
}

SOURCE = {
    "name": "Banco Central do Brasil — SGS (Sistema Gerenciador de Séries Temporais)",
    "portal": "https://dadosabertos.bcb.gov.br",
    "license": "Open Data Commons Open Database License (ODbL)",
}


class IndicatorUnavailable(RuntimeError):
    pass


def _br_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def fetch_series(key: str, *, session: requests.Session | None = None) -> list[dict]:
    spec = SERIES[key]
    end = date.today()
    start = end - timedelta(days=spec["window_days"])
    url = current_app.config["BCB_SGS_BASE"].format(codigo=spec["code"])
    params = {"formato": "json", "dataInicial": _br_date(start), "dataFinal": _br_date(end)}
    http = session or requests
    r = http.get(url, params=params, timeout=15, headers={"Accept": "application/json", "User-Agent": "ZenithInvest/1.0"})
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        raise IndicatorUnavailable("resposta inesperada")
    out = []
    for item in data:
        try:
            d = datetime.strptime(item["data"], "%d/%m/%Y").date()
            v = Decimal(str(item["valor"]).replace(",", "."))
        except (KeyError, ValueError, ArithmeticError):
            continue
        out.append({"date": d.isoformat(), "value": str(v)})
    if not out:
        raise IndicatorUnavailable("série vazia")
    return out


def get_series(key: str, *, force: bool = False) -> dict:
    """Retorna {points, fetched_at, stale, error} usando cache."""
    db = get_db()
    row = db.execute("SELECT fetched_at, payload FROM indicator_cache WHERE series=?", (key,)).fetchone()
    ttl = timedelta(hours=current_app.config["INDICATOR_CACHE_HOURS"])
    if row:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(row["fetched_at"])
        # Consulta forçada só após 10 minutos, para não sobrecarregar o serviço público.
        if age < (timedelta(minutes=10) if force else ttl):
            return {"points": json.loads(row["payload"]), "fetched_at": row["fetched_at"], "stale": False, "error": None}
    if not current_app.config.get("INDICATORS_ENABLED", True):
        if row:
            return {"points": json.loads(row["payload"]), "fetched_at": row["fetched_at"], "stale": True, "error": "desativado"}
        return {"points": [], "fetched_at": None, "stale": True, "error": "A consulta de indicadores está desativada."}
    try:
        points = fetch_series(key)
    except Exception as exc:  # rede, HTTP, JSON
        log.warning("Falha ao consultar série %s do SGS: %s", key, type(exc).__name__)
        if row:
            return {"points": json.loads(row["payload"]), "fetched_at": row["fetched_at"], "stale": True,
                    "error": "Não foi possível atualizar agora; exibindo a última consulta salva."}
        return {"points": [], "fetched_at": None, "stale": True,
                "error": "O serviço do Banco Central não respondeu. Tente novamente mais tarde."}
    fetched = now_iso()
    db.execute(
        "INSERT INTO indicator_cache(series, fetched_at, payload) VALUES (?,?,?) "
        "ON CONFLICT(series) DO UPDATE SET fetched_at=excluded.fetched_at, payload=excluded.payload",
        (key, fetched, json.dumps(points)),
    )
    db.commit()
    return {"points": points, "fetched_at": fetched, "stale": False, "error": None}


def accumulate(monthly_pct: list[Decimal]) -> Decimal:
    """Acumula variações mensais: ∏(1 + v/100) − 1, em %."""
    f = Decimal(1)
    for v in monthly_pct:
        f *= Decimal(1) + v / 100
    return ((f - 1) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def annualize_daily(pct_day: Decimal) -> Decimal:
    f = (Decimal(1) + pct_day / 100) ** 252
    return ((f - 1) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def monthly_last(points: list[dict]) -> list[dict]:
    """Último valor de cada mês (para gráficos de séries diárias)."""
    by: dict[str, dict] = {}
    for p in points:
        by[p["date"][:7]] = p
    return [by[k] for k in sorted(by)]


def summarize(key: str, data: dict) -> dict:
    spec = SERIES[key]
    pts = data["points"]
    out = {"key": key, **{k: spec[k] for k in ("name", "unit", "periodicity", "what", "daily_life", "limits", "code")},
           "fetched_at": data["fetched_at"], "stale": data["stale"], "error": data["error"], "available": bool(pts)}
    if not pts:
        return out
    last = pts[-1]
    lv = Decimal(last["value"])
    out["last_date"] = last["date"]
    if spec["kind"] == "taxa":
        out["headline"] = lv
        out["headline_unit"] = "% a.a."
        chart = monthly_last(pts)
    elif spec["kind"] == "taxa_diaria":
        out["headline"] = annualize_daily(lv)
        out["headline_unit"] = "% a.a."
        out["raw_value"] = lv
        chart = [{"date": p["date"], "value": str(annualize_daily(Decimal(p["value"])))} for p in monthly_last(pts)]
    elif spec["kind"] == "mensal":
        out["headline"] = lv
        out["headline_unit"] = "% no mês"
        last12 = [Decimal(p["value"]) for p in pts[-12:]]
        if len(last12) == 12:
            out["acc12"] = accumulate(last12)
            out["acc12_from"] = pts[-12]["date"]
        chart = pts[-24:]
    else:
        out["headline"] = lv
        out["headline_unit"] = spec["unit"]
        monthly = monthly_last(pts)
        if len(monthly) >= 13:
            base = Decimal(monthly[-13]["value"])
            out["var12"] = ((lv / base - 1) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        chart = monthly
    out["chart"] = [{"date": p["date"], "value": float(Decimal(p["value"]))} for p in chart]
    return out


def all_indicators(force: bool = False) -> list[dict]:
    return [summarize(k, get_series(k, force=force)) for k in SERIES]


def purchasing_power(monthly_expenses_cents: int, ipca_acc12: Decimal | None) -> dict | None:
    """Quanto a mais seria preciso para manter o mesmo padrão de gastos, pela inflação média (IPCA 12m)."""
    if not monthly_expenses_cents or ipca_acc12 is None:
        return None
    extra = (Decimal(monthly_expenses_cents) * ipca_acc12 / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return {"base": monthly_expenses_cents, "pct": ipca_acc12, "extra": int(extra)}


def real_rate(nominal_pct: Decimal | None, inflation_pct: Decimal | None) -> Decimal | None:
    """Juro real aproximado (fórmula de Fisher): (1+n)/(1+i) − 1."""
    if nominal_pct is None or inflation_pct is None:
        return None
    r = (Decimal(1) + nominal_pct / 100) / (Decimal(1) + inflation_pct / 100) - 1
    return (r * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
