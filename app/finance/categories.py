"""Categorias e sugestão automática de classificação.

A sugestão é sempre marcada como "sugestão" com um grau de confiança; só vira
certeza quando o usuário confirma ou quando vem de uma regra criada por ele.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..importers.common import norm

# chave: (rótulo, ícone, cor, natureza típica)
CATEGORIES: dict[str, tuple[str, str, str, str]] = {
    "moradia": ("Moradia", "home", "#7C8CFF", "fixa"),
    "alimentacao": ("Alimentação", "food", "#FF9F6B", "variavel"),
    "transporte": ("Transporte", "car", "#4CC9F0", "variavel"),
    "saude": ("Saúde", "health", "#FF6B8B", "variavel"),
    "educacao": ("Educação", "edu", "#B49CFF", "fixa"),
    "lazer": ("Lazer", "fun", "#FFC857", "variavel"),
    "compras": ("Compras", "shop", "#F28AD8", "variavel"),
    "assinaturas": ("Assinaturas", "tv", "#5EE6C0", "fixa"),
    "servicos": ("Serviços", "wrench", "#8FB8DE", "fixa"),
    "impostos": ("Impostos e tarifas", "percent", "#E07A5F", "variavel"),
    "investimentos": ("Investimentos", "piggy", "#2BD4A4", "variavel"),
    "transferencias": ("Transferências", "transfer", "#9AA4B8", "variavel"),
    "receitas": ("Receitas", "coin", "#3DDC97", "variavel"),
    "outros": ("Outros", "more", "#6B7489", "variavel"),
}

CATEGORY_KEYS = list(CATEGORIES)


def label(key: str | None) -> str:
    return CATEGORIES.get(key or "outros", CATEGORIES["outros"])[0]


def color(key: str | None) -> str:
    return CATEGORIES.get(key or "outros", CATEGORIES["outros"])[2]


def icon(key: str | None) -> str:
    return CATEGORIES.get(key or "outros", CATEGORIES["outros"])[1]


def nature(key: str | None) -> str:
    return CATEGORIES.get(key or "outros", CATEGORIES["outros"])[3]


# (expressão, categoria, confiança). Avaliadas em ordem; vale a primeira.
_RULES: list[tuple[str, str, float]] = [
    # Receitas financeiras específicas primeiro: "juros" isolado não significa despesa.
    (r"\b(rendimento(?:s)?|remuneracao(?: de saldo)?|juros recebidos|juros sobre capital(?: proprio)?|credito de juros|dividendo(?:s)?|provento(?:s)?|cashback|estorno|reembolso|devolucao|salario|folha de pagamento|pro labore|deposito recebido|pix recebido|ted recebida|transferencia recebida|venda recebida|recebimento de cliente|cobranca recebida)\b", "receitas", 0.92),
    # Aplicações, resgates e produtos de investimento permanecem identificados como investimentos.
    (r"\b(aplicacao|aplic\b|resgate|cdb|lci|lca|tesouro|poupanca|invest(?:imento)?|corretora|rdb|fundo(?:s)? de investimento|previdencia|xp invest|rico|clear|nu invest|itau corretora|btg investimentos)\b", "investimentos", 0.88),
    # Tarifas, tributos e juros cobrados.
    (r"\b(tarifa|tar\b|tar\.|taxa(?:s)?(?:\s+(?:do|da|de)\s*(?:pix|boleto|cartao|transferencia|saque|manutencao|conta|bancaria|bancarias))?|mensageria|pacote (de )?servicos|cesta (de )?servicos|anuidade|iof|juros cobrados|juros de mora|multa|encargo|ir\b|irrf|darf|simples nacional|iptu|ipva|gps|inss|imposto|mensalidade conta|servicos bancarios)\b", "impostos", 0.9),
    # Assinaturas
    (r"\b(netflix|spotify|disney|hbo|max\b|prime video|amazon prime|youtube premium|deezer|globoplay|apple\.com|icloud|google one|google storage|paramount|crunchyroll|chatgpt|openai|adobe|microsoft 365|office 365|dropbox|canva|assinatura|anthropic|claude\.ai)\b", "assinaturas", 0.9),
    # Moradia
    (r"\b(aluguel|condominio|energia|enel|light\b|cemig|copel|celpe|coelba|cpfl|eletropaulo|sabesp|agua|saneamento|comgas|gas natural|imobiliaria|financiamento habitacional|habitacao)\b", "moradia", 0.85),
    # Serviços
    (r"\b(vivo|claro|tim\b|oi\b|net servicos|internet|telefon|celular|fibra|lavanderia|cartorio|correios|seguro|porto seguro|mapfre|sulamerica seguros)\b", "servicos", 0.75),
    # Alimentação
    (r"\b(ifood|i food|rappi|restaurante|lanchonete|padaria|panificadora|mercado|supermercado|supermerc|atacadao|assai|carrefour|pao de acucar|extra hiper|hortifruti|acougue|pizzaria|burger|mcdonald|bk\b|subway|starbucks|cafe|cafeteria|bar\b|emporio|sacolao|ze delivery|quitanda|doceria|sorveteria)\b", "alimentacao", 0.85),
    # Transporte
    (r"\b(uber|99\s?app|99 pop|99pop|cabify|posto|combustivel|gasolina|shell|ipiranga|petrobras|br mania|estacionamento|estapar|sem parar|conectcar|veloe|pedagio|metro|cptm|sptrans|bilhete unico|onibus|passagem|latam|gol linhas|azul linhas|bilhete|detran|oficina|autopecas|top\b)\b", "transporte", 0.85),
    # Saúde
    (r"\b(farmacia|drogaria|droga raia|drogasil|pague menos|pacheco|panvel|unimed|amil|bradesco saude|sulamerica saude|hapvida|notredame|clinica|hospital|laboratorio|exame|consulta|dentista|odonto|psicolog|fisioterapia|academia|smartfit|smart fit|bluefit)\b", "saude", 0.85),
    # Educação
    (r"\b(escola|colegio|faculdade|universidade|curso|udemy|alura|coursera|livraria|mensalidade escolar|material escolar|ensino|idiomas|wizard|cna\b|fisk)\b", "educacao", 0.85),
    # Lazer
    (r"\b(cinema|cinemark|ingresso|sympla|eventim|show|teatro|parque|viagem|hotel|airbnb|booking|decolar|steam|playstation|xbox|nintendo|jogo|clube)\b", "lazer", 0.8),
    # Compras
    (r"\b(amazon|mercado livre|mercadolivre|mercadopago|shopee|magalu|magazine luiza|americanas|casas bahia|shein|aliexpress|renner|riachuelo|c&a|cea\b|zara|leroy merlin|kalunga|loja|shopping|centauro|netshoes|natura|boticario)\b", "compras", 0.75),
    # Transferências e saques
    (r"\b(pix|ted\b|doc\b|transf|transferencia|saque|tev\b)\b", "transferencias", 0.5),
]
_COMPILED = [(re.compile(rx), cat, conf) for rx, cat, conf in _RULES]


@dataclass
class Suggestion:
    category: str
    confidence: float
    source: str  # "sugestao" | "regra"
    reason: str


def merchant_key(description: str) -> str:
    """Chave estável do estabelecimento/contraparte para agrupar e criar regras."""
    d = norm(description)
    d = re.sub(r"\b(compra|cartao|cart|deb|debito|credito|cred|visa|master|mastercard|elo|mc|pix|ted|doc|pagto|pagamento|pag|transf|enviado|enviada|recebido|recebida|qr|cod|codigo|parc|parcela|no|na|em|de|do|da|para)\b", " ", d)
    d = re.sub(r"\d{1,2}/\d{1,2}(/\d{2,4})?", " ", d)
    d = re.sub(r"\b\d+\b", " ", d)
    d = re.sub(r"[*#:/\\\-–—_.,()]", " ", d)
    d = re.sub(r"\s+", " ", d).strip()
    return d[:60]


def suggest(description: str, amount_cents: int | None, user_rules: list[tuple[str, str]] | None = None) -> Suggestion:
    d = norm(description)
    for pattern, cat in user_rules or []:
        if pattern and pattern in d:
            return Suggestion(cat, 1.0, "regra", f"Regra sua: descrições com \"{pattern}\"")
    for rx, cat, conf in _COMPILED:
        if rx.search(d):
            # Coerência com o sinal: receitas só para entradas.
            if cat == "receitas" and amount_cents is not None and amount_cents < 0:
                continue
            if cat == "transferencias" and amount_cents is not None and amount_cents > 0:
                return Suggestion("receitas", 0.45, "sugestao", "Recebimento por transferência/Pix")
            return Suggestion(cat, conf, "sugestao", "Palavras-chave na descrição")
    if amount_cents is not None and amount_cents > 0:
        return Suggestion("receitas", 0.35, "sugestao", "Entrada sem palavra-chave específica")
    return Suggestion("outros", 0.2, "sugestao", "Nenhuma palavra-chave reconhecida")
