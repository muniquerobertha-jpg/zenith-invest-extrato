"""Tradução de descrições bancárias para linguagem simples (motor de regras).

Mantém a descrição original intacta; gera apenas uma versão legível.
"""
from __future__ import annotations

import re

from ..importers.common import norm

_PATTERNS: list[tuple[str, str]] = [
    (r"^(pix recebido|pix rec|recebimento pix|pix credito)\b(?P<rest>.*)", "Pix recebido{from}"),
    (r"^(pix enviado|pix env|transf pix|pix transf|transferencia pix|pix)\b(?P<rest>.*)", "Pix enviado{to}"),
    (r"^(ted|doc|tev|transf|transferencia)\b.*(receb|cred)\w*(?P<rest>.*)", "Transferência recebida{from}"),
    (r"^(ted|doc|tev|transf|transferencia)\b(?P<rest>.*)", "Transferência enviada{to}"),
    (r"^(compra cartao deb|compra cartao|compra no debito|compra deb|deb compra|cartao debito|cartao deb|debito visa|debito master|elo debito|compra|cp)\b(?P<rest>.*)", "Compra no cartão{at}"),
    (r"^(pagto|pagamento|pag|pgto)\s*(de\s*)?(boleto|titulo|tit|cobranca)\b(?P<rest>.*)", "Pagamento de boleto{at}"),
    (r"^(pagto|pagamento|pag|pgto)\s*(fatura|cartao)\b(?P<rest>.*)", "Pagamento da fatura do cartão{at}"),
    (r"^(pagto|pagamento|pag|pgto)\b(?P<rest>.*)", "Pagamento{at}"),
    (r"^(saque|saq)\b(?P<rest>.*)", "Saque em dinheiro{at}"),
    (r"^(tar|tarifa)\b.*(pacote|cesta).*", "Tarifa mensal do pacote de serviços do banco"),
    (r"^(tar|tarifa)\b(?P<rest>.*)", "Tarifa bancária{at}"),
    (r"^iof\b.*", "IOF (imposto sobre operações financeiras)"),
    (r"^(juros|jur)\b.*(cheque especial|limite|ch esp).*", "Juros do cheque especial"),
    (r"^(juros|jur)\b(?P<rest>.*)", "Juros cobrados{at}"),
    (r"^(rend|rendimento|rendimentos|remuneracao)\b(?P<rest>.*)", "Rendimento do dinheiro guardado{at}"),
    (r"^(aplicacao|aplic|apl)\b(?P<rest>.*)", "Dinheiro aplicado em investimento{at}"),
    (r"^(resgate|resg)\b(?P<rest>.*)", "Resgate de investimento{at}"),
    (r"^(deposito|dep)\b(?P<rest>.*)", "Depósito{at}"),
    (r"^(estorno|est)\b(?P<rest>.*)", "Estorno (valor devolvido){at}"),
    (r"^(salario|pagamento de salario|folha|cred salario|credito salario)\b(?P<rest>.*)", "Salário recebido{from}"),
    (r"^(deb aut|debito automatico|deb automatico|db aut)\b(?P<rest>.*)", "Débito automático{at}"),
    (r"^anuidade\b.*", "Anuidade do cartão"),
]
_COMPILED = [(re.compile(p), t) for p, t in _PATTERNS]


def _party(rest: str) -> str:
    r = re.sub(r"\d{1,2}/\d{1,2}(/\d{2,4})?", " ", rest)
    r = re.sub(r"\b\d{3,}\b", " ", r)
    r = re.sub(r"[*#:/\\_]+", " ", r)
    r = re.sub(r"\b(env|rec|des|deb|cred|qr|cod|mc|visa|master|elo)\b", " ", r)
    r = re.sub(r"^[\s\-–—]*((para|p/|de|do|da|no|na|em|enviado|enviada|recebido|recebida)\s+)+", "", r.strip(" -–—"))
    r = re.sub(r"\s+", " ", r).strip(" -–—.")
    if len(r) < 2:
        return ""
    small = {"de", "da", "do", "dos", "das", "e"}
    return " ".join(w if w in small else (w.capitalize() if len(w) > 2 else w.upper()) for w in r.split())[:48]


def simplify(description: str) -> str:
    d = norm(description)
    for rx, tmpl in _COMPILED:
        m = rx.match(d)
        if not m:
            continue
        party = _party(m.groupdict().get("rest") or "")
        return tmpl.format(
            to=f" para {party}" if party else "",
            **{"from": f" de {party}" if party else ""},
            at=f" — {party}" if party else "",
        )
    # Sem padrão: apenas organiza maiúsculas/minúsculas.
    clean = re.sub(r"\s+", " ", re.sub(r"[*_#]+", " ", description)).strip()
    if clean.isupper():
        clean = " ".join(w.capitalize() if len(w) > 2 else w for w in clean.lower().split())
    return clean[:80]
