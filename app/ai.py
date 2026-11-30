"""Camada opcional de IA generativa (desligada por padrão).

Regras de segurança da IA no Zenith Invest:
- Recebe apenas números JÁ calculados pelo sistema (agregados), nunca o extrato bruto.
- Não pode criar valores: o texto devolvido é conferido e qualquer valor em R$
  que não exista nos fatos enviados faz a resposta ser descartada.
- A resposta é exibida como "texto gerado por IA", separado dos fatos.
- A chave fica apenas no servidor (variável de ambiente ANTHROPIC_API_KEY).
"""
from __future__ import annotations

import json
import logging
import re

import requests
from flask import current_app

log = logging.getLogger("zenith")

_MONEY = re.compile(r"R\$\s?\d{1,3}(?:\.\d{3})*,\d{2}")


def enabled() -> bool:
    return bool(current_app.config.get("AI_ENABLED"))


def narrate(facts: list[str]) -> str | None:
    if not enabled() or not facts:
        return None
    prompt = (
        "Você ajuda pessoas comuns a entender o próprio extrato. Reescreva os FATOS abaixo em um parágrafo curto, "
        "em português do Brasil, linguagem simples e acolhedora. Regras: não acrescente nenhum número, valor, data "
        "ou fato que não esteja nos FATOS; não dê recomendação de investimento; se algo for incerto, diga que é "
        "uma possibilidade.\n\nFATOS:\n- " + "\n- ".join(facts)
    )
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": current_app.config["ANTHROPIC_API_KEY"],
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            data=json.dumps({"model": current_app.config["AI_MODEL"], "max_tokens": 400,
                             "messages": [{"role": "user", "content": prompt}]}),
            timeout=20,
        )
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
    except Exception:
        log.warning("IA indisponível; usando apenas o resumo calculado.")
        return None
    return text.strip() if validate(text, facts) else None


def validate(text: str, facts: list[str]) -> bool:
    """Descarta o texto se ele citar algum valor em reais ausente dos fatos."""
    allowed = set(_MONEY.findall(" ".join(facts)))
    used = set(_MONEY.findall(text))
    return bool(text.strip()) and used <= allowed
