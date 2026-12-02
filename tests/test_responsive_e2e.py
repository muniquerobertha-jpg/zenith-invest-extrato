"""Teste de ponta a ponta em navegador real: layout sem rolagem horizontal e sem erros de JS.

É ignorado automaticamente se o Playwright/Chromium não estiver instalado.
"""
import os
import re
import threading

import pytest

pw = pytest.importorskip("playwright.sync_api")

from werkzeug.serving import make_server  # noqa: E402

from conftest import confirm, register, upload  # noqa: E402
from fixtures_factory import CSV_BR, OFX_V1, OFX_V1_NOV, pdf_text_bytes  # noqa: E402

os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers")
PAGES = ["/importar/4", "/importar/1",
         "/painel", "/painel?periodo=mes", "/extrato", "/importar", "/analise", "/graficos", "/categorias",
         "/indicadores", "/relatorios", "/configuracoes", "/perfil", "/ajuda", "/extrato/1"]


@pytest.fixture()
def live(app):
    c = app.test_client()
    register(c, email="e2e@example.com")
    for name, data in (("a.ofx", OFX_V1.encode()), ("b.ofx", OFX_V1_NOV.encode()), ("c.csv", CSV_BR.encode())):
        r = upload(c, name, data)
        confirm(c, int(re.search(r"/importar/(\d+)", r.headers["Location"]).group(1)))
    upload(c, "em-revisao.pdf", pdf_text_bytes())  # documento 4 fica na etapa de revisão
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.mark.parametrize("width,height", [(390, 844), (768, 1024), (1440, 900)])
def test_pages_fit_viewport_without_js_errors(live, width, height):
    try:
        p = pw.sync_playwright().start()
        browser = p.chromium.launch()
    except Exception as exc:  # navegador ausente
        pytest.skip(f"Chromium indisponível: {exc}")
    try:
        page = browser.new_page(viewport={"width": width, "height": height})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(live + "/entrar")
        page.fill("#email", "e2e@example.com")
        page.fill("#password", "SenhaForte123")
        page.click("button[type=submit]")
        page.wait_for_url("**/painel")
        for path in PAGES:
            page.goto(live + path)
            page.wait_for_load_state("networkidle")
            overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 1, f"{path} tem rolagem horizontal de {overflow}px em {width}px"
        # Passos da importação: números visíveis 1, 2, 3 e estado de cada etapa, em qualquer largura.
        esperado = {"/importar": ["is-current", "is-pending", "is-pending"],
                    "/importar/4": ["is-done", "is-current", "is-pending"],
                    "/importar/1": ["is-done", "is-done", "is-done"]}
        for path, estados in esperado.items():
            page.goto(live + path)
            itens = page.locator(".stepper li")
            assert itens.count() == 3
            assert [itens.nth(i).get_attribute("class") for i in range(3)] == estados, path
            titulos = [itens.nth(i).locator("strong").inner_text() for i in range(3)]
            assert titulos == ["1. Enviar extrato", "2. Revisar lançamentos", "3. Confirmar importação"], path
            for i in range(3):
                assert itens.nth(i).is_visible() and itens.nth(i).bounding_box()["width"] > 60
        # Novo usuário: os 3 passos da tela inicial do painel aparecem como 1, 2 e 3 (antes: 1, 1, 1).
        page.context.clear_cookies()
        page.goto(live + "/criar-conta")
        page.fill("#name", "Novo"); page.fill("#email", f"novo{width}@example.com")
        page.fill("#password", "SenhaForte123"); page.fill("#password2", "SenhaForte123")
        page.check("input[name=consent]"); page.click("button[type=submit]"); page.wait_for_url("**/importar")
        page.goto(live + "/painel")
        assert page.locator(".onboard .step-n").all_inner_texts() == ["1", "2", "3"]
        page.context.clear_cookies()
        page.goto(live + "/entrar")
        page.fill("#email", "e2e@example.com"); page.fill("#password", "SenhaForte123")
        page.click("button[type=submit]"); page.wait_for_url("**/painel")
        charts = page.goto(live + "/graficos") and page.locator("[data-chart] svg").count()
        assert charts >= 3, "gráficos devem ser desenhados com dados reais"
        assert errors == [], errors
    finally:
        browser.close()
        p.stop()
