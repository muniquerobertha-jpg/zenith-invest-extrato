import csv
import io
import re
from decimal import Decimal

import pytest

from app.finance import analytics as an
from app.finance.categories import merchant_key, suggest
from app.finance.simplify import simplify
from conftest import confirm, csrf_of, upload
from fixtures_factory import OFX_V1, OFX_V1_NOV


def tx(id_, date, amount, desc="X", cat="outros", transfer=0, balance=None, src="sugestao", conf=0.9):
    return {"id": id_, "date": date, "amount_cents": amount, "description_original": desc, "description_simple": desc,
            "category": cat, "is_transfer": transfer, "balance_cents": balance, "account_id": 1, "category_source": src,
            "category_confidence": conf, "transfer_reason": None, "document_id": 1}


SAMPLE = [
    tx(1, "2026-09-05", 400000, "SALARIO", "receitas"),
    tx(2, "2026-09-10", -150000, "ALUGUEL", "moradia"),
    tx(3, "2026-09-12", -5490, "NETFLIX", "assinaturas"),
    tx(4, "2026-10-05", 400000, "SALARIO", "receitas"),
    tx(5, "2026-10-10", -150000, "ALUGUEL", "moradia"),
    tx(6, "2026-10-12", -5490, "NETFLIX", "assinaturas"),
    tx(7, "2026-10-20", -80000, "LOJA", "compras"),
    tx(8, "2026-10-21", -50000, "APLICACAO", "investimentos", transfer=1),
    tx(9, "2026-12-01", -1000, "PADARIA", "alimentacao"),
]


def test_totals_known_case():
    t = an.totals(SAMPLE)
    assert t.income == 800000
    assert t.expenses == 150000 + 5490 + 150000 + 5490 + 80000 + 1000
    assert t.result == 800000 - 391980
    assert t.transfers_out == 50000 and t.transfers_in == 0


def test_by_month_fills_gaps():
    months = an.by_month(SAMPLE)
    assert [m["month"] for m in months] == ["2026-09", "2026-10", "2026-11", "2026-12"]
    assert months[2]["count"] == 0 and months[2]["result"] == 0
    assert months[1]["expenses"] == 235490
    assert sum(m["result"] for m in months) == an.totals(SAMPLE).result


def test_by_category_shares_sum_to_total():
    cats = an.by_category(SAMPLE)
    assert sum(c["total"] for c in cats) == an.totals(SAMPLE).expenses
    assert cats[0]["key"] == "moradia" and cats[0]["total"] == 300000
    assert all(c["key"] != "investimentos" for c in cats)


def test_recurring_detection():
    rec = an.recurring(SAMPLE)
    keys = {r["key"] for r in rec}
    assert "aluguel" in keys and "netflix" in keys and "loja" not in keys
    netflix = next(r for r in rec if r["key"] == "netflix")
    assert netflix["typical"] == 5490 and netflix["months"] == 2


def test_recurring_ignores_very_different_values():
    data = [tx(1, "2026-09-01", -10000, "MERCADO"), tx(2, "2026-10-01", -90000, "MERCADO")]
    assert an.recurring(data) == []


def test_compare_periods():
    sep = [x for x in SAMPLE if x["date"].startswith("2026-09")]
    octo = [x for x in SAMPLE if x["date"].startswith("2026-10")]
    c = an.compare(octo, sep)
    assert c["expenses"]["now"] == 235490 and c["expenses"]["before"] == 155490
    assert c["expenses"]["diff"] == 80000
    assert c["expenses"]["pct"] == 51.4  # 80000/155490 = 51,45% → truncado a 1 casa
    comp = next(x for x in c["categories"] if x["key"] == "compras")
    assert comp["before"] == 0 and comp["pct"] is None


def test_fixed_variable():
    fv = an.fixed_variable(SAMPLE)
    assert fv["fixed"] == 300000 + 10980
    assert fv["variable"] == 81000
    assert fv["fixed"] + fv["variable"] == an.totals(SAMPLE).expenses


def test_organization_score():
    score = an.organization_score(SAMPLE, an.by_month(SAMPLE), an.fixed_variable(SAMPLE))
    poup = next(s for s in score if s["key"] == "poupanca")
    assert poup["value"] == pytest.approx(51.0, abs=0.1)


@pytest.mark.parametrize("desc,amount,cat", [
    ("NETFLIX.COM", -5490, "assinaturas"), ("IFOOD *RESTAURANTE", -3000, "alimentacao"), ("UBER *TRIP", -2000, "transporte"),
    ("DROGASIL 123", -4000, "saude"), ("TAR PACOTE SERVICOS", -3990, "impostos"), ("CRED SALARIO EMPRESA", 500000, "receitas"),
    ("APLICACAO CDB", -100000, "investimentos"), ("PAGTO ALUGUEL", -150000, "moradia"), ("PIX RECEBIDO JOAO", 1000, "receitas"),
    ("QUALQUER COISA", -100, "outros"),
])
def test_suggestions(desc, amount, cat):
    s = suggest(desc, amount)
    assert s.category == cat
    assert s.source == "sugestao" and s.confidence < 1


def test_user_rule_wins():
    s = suggest("COMPRA CARTAO PADARIA DO ZE", -1000, [("padaria do ze", "lazer")])
    assert (s.category, s.source, s.confidence) == ("lazer", "regra", 1.0)


def test_simplify_and_merchant_key():
    assert simplify("PIX ENV 14/10 MARIA S OLIVEIRA") == "Pix enviado para Maria S Oliveira"
    assert simplify("TAR PACOTE SERVICOS") == "Tarifa mensal do pacote de serviços do banco"
    assert simplify("IOF") == "IOF (imposto sobre operações financeiras)"
    assert simplify("SAQUE 24H") .startswith("Saque em dinheiro")
    assert merchant_key("COMPRA CARTAO DEB 12/10 SUPERMERCADO EXEMPLO 1234") == "supermercado exemplo"


# ------------------------------------------------------------------ relatórios
@pytest.fixture()
def with_data(logged):
    for name, data in (("out.ofx", OFX_V1), ("nov.ofx", OFX_V1_NOV)):
        r = upload(logged, name, data.encode())
        did = int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1))
        confirm(logged, did)
    return logged


@pytest.mark.parametrize("kind", ["mensal", "entradas_saidas", "categorias", "comparativo", "recorrentes", "historico"])
def test_reports_pdf_and_csv(with_data, kind):
    r = with_data.get(f"/relatorios/{kind}.pdf?periodo=mes")
    assert r.status_code == 200 and r.data[:5] == b"%PDF-" and r.mimetype == "application/pdf"
    r = with_data.get(f"/relatorios/{kind}.csv?periodo=mes")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert text.startswith("﻿")


def test_report_csv_values(with_data):
    text = with_data.get("/relatorios/mensal.csv?periodo=tudo").get_data(as_text=True).lstrip("﻿")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    assert any("nov.ofx" in r[0] for r in rows if r), "origem identificada"
    total = next(r for r in rows if r and r[0] == "Total")
    assert total[1:4] == ["10000,00", "4220,05", "5779,95"]
    comp = with_data.get("/relatorios/comparativo.csv?periodo=mes").get_data(as_text=True)
    assert "Saídas;2204,90;2015,15;189,75" in comp


def test_report_pdf_has_text(with_data):
    import pypdf

    data = with_data.get("/relatorios/mensal.pdf?periodo=tudo").data
    txt = "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(data)).pages)
    assert "Resumo financeiro mensal" in txt and "R$ 10.000,00" in txt and "out.ofx" in txt


def test_reports_require_data(logged):
    assert logged.get("/relatorios/mensal.pdf").status_code == 400


def test_csv_formula_injection_escaped():
    from app.reports import transactions_csv

    out = transactions_csv([{"date": "2026-10-01", "description_original": "=HYPERLINK(\"x\")", "description_simple": "+cmd",
                             "amount_cents": -100, "category": "outros", "is_transfer": 0}])
    assert "'=HYPERLINK" in out and "'+cmd" in out and ";-1,00;" in out


# ------------------------------------------------------------------ indicadores
class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")

    def json(self):
        return self.payload


def test_indicator_math():
    from app import indicators as ind

    assert ind.accumulate([Decimal("0.5")] * 12) == Decimal("6.17")
    assert ind.annualize_daily(Decimal("0.055131")) == Decimal("14.90")
    assert ind.real_rate(Decimal("15"), Decimal("5")) == Decimal("9.52")
    pp = ind.purchasing_power(300000, Decimal("4.50"))
    assert pp["extra"] == 13500


def test_indicators_fetch_cache_and_failure(app, monkeypatch):
    from app import indicators as ind

    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, params))
        assert "dataInicial" in params and "dataFinal" in params, "filtro de datas é obrigatório no SGS"
        if "sgs.433" in url:
            return FakeResp([{"data": f"01/{m:02d}/2026", "valor": "0,40"} for m in range(1, 13)])
        if "sgs.1/" in url or url.endswith("sgs.1/dados"):
            return FakeResp([{"data": "28/11/2025", "valor": "5,0000"}, {"data": "27/11/2026", "valor": "5,5000"}])
        return FakeResp([{"data": "27/11/2026", "valor": "15,00"}])

    monkeypatch.setattr(ind.requests, "get", fake_get)
    app.config["INDICATORS_ENABLED"] = True
    with app.app_context():
        items = {i["key"]: i for i in ind.all_indicators()}
        assert items["ipca"]["acc12"] == ind.accumulate([Decimal("0.40")] * 12)
        assert items["selic"]["headline"] == Decimal("15.00") and items["selic"]["last_date"] == "2026-11-27"
        n = len(calls)
        ind.all_indicators()
        assert len(calls) == n, "segunda consulta usa o cache"

        def boom(*a, **k):
            raise ConnectionError("fora do ar")

        monkeypatch.setattr(ind.requests, "get", boom)
        assert ind.get_series("selic", force=True)["stale"] is False, "consulta forçada respeita 10 min"
        from app.db import get_db

        get_db().execute("UPDATE indicator_cache SET fetched_at='2020-01-01T00:00:00+00:00'")
        get_db().commit()
        data = ind.get_series("selic", force=True)
        assert data["stale"] and data["points"] and "última consulta salva" in data["error"]
        data = ind.get_series("euro", force=True)
        assert data["points"] == [] or data["stale"]


def test_indicators_page_unavailable_is_honest(client):
    html = client.get("/indicadores").get_data(as_text=True)
    assert "não são cotações em tempo real" in html
    assert "Indisponível" in html or "Oficial" in html


def test_ai_validation_rejects_invented_values():
    from app.ai import validate

    facts = ["Entraram R$ 1.000,00 e saíram R$ 500,00."]
    assert validate("Você recebeu R$ 1.000,00 e gastou R$ 500,00.", facts)
    assert not validate("Você recebeu R$ 1.000,00 e gastou R$ 700,00.", facts)
