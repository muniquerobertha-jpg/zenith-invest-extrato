# Indicadores econômicos

**Fonte:** Banco Central do Brasil — SGS (Sistema Gerenciador de Séries Temporais), pelo portal de dados abertos <https://dadosabertos.bcb.gov.br>.
**Licença:** Open Data Commons Open Database License (ODbL), com atribuição da fonte.

| Indicador | Código SGS | Periodicidade | Como o Zenith apresenta |
|---|---|---|---|
| Selic (meta) | 432 | diária (meta definida pelo Copom) | % ao ano, último valor |
| CDI | 12 | diária, em dias úteis | taxa diária convertida para ano: (1 + d)^252 − 1 |
| IPCA | 433 | mensal (IBGE) | variação do mês e acumulado em 12 meses: ∏(1 + vᵢ) − 1 |
| IGP-M | 189 | mensal (FGV) | variação do mês e acumulado em 12 meses |
| Dólar (venda) | 1 | diária, em dias úteis | R$ por US$; variação em 12 meses quando houver histórico |
| Euro (venda) | 21619 | diária, em dias úteis | R$ por €; variação em 12 meses quando houver histórico |

## Como os dados são consultados

- Endpoint: `https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados?formato=json&dataInicial=dd/MM/aaaa&dataFinal=dd/MM/aaaa`.
- O filtro de datas é **obrigatório** desde março de 2025, com janela máxima de 10 anos. O Zenith consulta de 13 a 26 meses.
- A resposta fica em cache por 6 horas (`ZENITH_INDICATOR_CACHE_HOURS`), para não sobrecarregar o serviço.
- Se a consulta falhar, aparecem os últimos dados salvos com o selo "Desatualizado". Sem dados salvos, o cartão mostra "Indisponível". **Nenhum valor é inventado.**
- Os valores mostram sempre a **data do último valor divulgado** e nunca são apresentados como cotação em tempo real.
- A coleta é feita pela API oficial, sem *scraping*.

## Impacto no bolso (estimativas marcadas como tal)

- **Inflação sobre o seu gasto**: média de saídas dos últimos 3 meses × IPCA acumulado em 12 meses.
- **Juro real aproximado**: (1 + Selic) / (1 + IPCA 12m) − 1. A taxa anunciada é comparada com a inflação passada, antes de impostos.

## Fora do escopo

Cotações de ações e fundos (B3, CVM, provedores de mercado) exigem licença de redistribuição e não foram contratadas. Os dados abertos da CVM descrevem fundos e companhias, mas não oferecem cotação em tempo real.
