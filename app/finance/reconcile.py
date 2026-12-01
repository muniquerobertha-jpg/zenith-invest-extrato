"""Reconciliação de saldos de um documento importado.

Só declara "conferido" quando há evidência no próprio documento:
1. Saldo inicial + soma das movimentações = saldo final (exige os dois saldos informados).
2. Saldo de cada linha = saldo da linha anterior + valor da linha (exige saldo por linha).
Sem esses dados, o resultado é "insuficiente", com a explicação do que falta.

Entram no cálculo as movimentações que efetivamente aconteceram na conta, segundo o documento:
lançamentos incluídos (inclusive transferências e aplicações, que também movem o saldo),
lançamentos incluídos manualmente e os que ficaram de fora apenas por já terem sido importados
antes (duplicidade), porque eles também constam do extrato. Linhas excluídas pela pessoa por
não serem movimentação não entram.
"""
from __future__ import annotations

from ..money import format_brl


def _counts(row: dict) -> bool:
    if row.get("amount_cents") is None:
        return False
    return bool(row.get("include")) or bool(row.get("duplicate_of"))


def reconcile(rows: list[dict], opening: int | None, closing: int | None) -> dict:
    """rows na ordem do documento (por id). Retorna status, verificações e mensagem."""
    movimentos = [r for r in rows if _counts(r)]
    soma = sum(r["amount_cents"] for r in movimentos)
    checks: list[dict] = []

    # 1) Saldo inicial + movimentações = saldo final
    if opening is not None and closing is not None:
        calculado = opening + soma
        ok = calculado == closing
        checks.append({
            "nome": "Saldo inicial + movimentações = saldo final",
            "ok": ok,
            "detalhe": (f"{format_brl(opening)} + ({format_brl(soma, signed=True)}) = {format_brl(calculado)}; "
                        f"o documento informa {format_brl(closing)}"
                        + ("" if ok else f" — diferença de {format_brl(closing - calculado, signed=True)}")),
        })

    # 2) Saldo linha a linha (quando o documento traz saldo em cada linha)
    com_saldo = [r for r in rows if r.get("balance_cents") is not None and _counts(r) and r.get("origin") != "manual"]
    if len(com_saldo) >= 2 or (com_saldo and opening is not None):
        anterior = opening
        divergentes = []
        verificadas = 0
        for r in rows:
            if r.get("origin") == "manual" or not _counts(r):
                continue
            if r.get("balance_cents") is None:
                anterior = None
                continue
            if anterior is not None:
                verificadas += 1
                if anterior + r["amount_cents"] != r["balance_cents"]:
                    divergentes.append(r.get("row_ref") or f"lançamento {r.get('id')}")
            anterior = r["balance_cents"]
        if verificadas:
            checks.append({
                "nome": "Saldo de cada linha confere com o valor da linha",
                "ok": not divergentes,
                "detalhe": (f"{verificadas} linha(s) verificadas" if not divergentes else
                            f"{len(divergentes)} de {verificadas} linha(s) não conferem: " + ", ".join(divergentes[:5])
                            + (" …" if len(divergentes) > 5 else "")),
            })

    if not checks:
        faltam = []
        if opening is None:
            faltam.append("saldo inicial")
        if closing is None:
            faltam.append("saldo final")
        return {
            "status": "insuficiente",
            "checks": [],
            "mensagem": "Não foi possível reconciliar: o documento não informa "
                        + (" nem ".join(faltam) if faltam else "saldo por linha")
                        + ". Os lançamentos foram lidos, mas não há como conferir o total pelo saldo do banco.",
            "soma": soma,
        }
    ok = all(c["ok"] for c in checks)
    return {
        "status": "conferido" if ok else "divergente",
        "checks": checks,
        "mensagem": ("Os saldos informados pelo banco conferem com os lançamentos." if ok else
                     "Os saldos informados pelo banco NÃO conferem com os lançamentos. Revise valores, sinais "
                     "e linhas excluídas; confira também a lista de linhas não reconhecidas."),
        "soma": soma,
    }
