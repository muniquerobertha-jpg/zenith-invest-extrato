# Zenith Invest

**Hacklab Glina 2026 · Desafio 03 — “Extrato que qualquer um entende”**

O Zenith Invest transforma extratos bancários em informações claras. A pessoa envia o arquivo do banco (OFX, CSV, XLSX ou PDF, inclusive digitalizado). O sistema lê cada lançamento, traduz os códigos bancários para linguagem simples e mostra quanto entrou, quanto saiu, para onde foi o dinheiro e o que merece atenção. Nenhum número é inventado.

## Funcionalidades

| Área | O que faz |
|---|---|
| **Importação** | OFX 1.x/2.x, CSV (separadores `;` `,` tab), XLSX, PDF com texto e PDF digitalizado (OCR com Tesseract em português). O formato é identificado pelo conteúdo do arquivo. Linhas de "saldo anterior" e "saldo do dia" são separadas das movimentações. Em PDFs, o sinal de cada valor é confirmado pela variação do saldo. |
| **Revisão** | Nada entra no painel sem confirmação. Dados incertos (valor ilegível, ano deduzido, sinal ausente) aparecem destacados com o motivo. A descrição original é sempre preservada. |
| **Duplicidades** | Arquivo idêntico é bloqueado (SHA-256). Lançamentos repetidos entre extratos são marcados e excluídos por padrão. |
| **Painel** | Saldo consolidado (só quando o banco informa), entradas, saídas, resultado, evolução, categorias, maiores despesas, recorrências, alertas, comparação com o período anterior e resumo em linguagem simples. |
| **Extrato inteligente** | Pesquisa, filtros, ordenação, edição de categorias, detalhamento, possíveis duplicidades, exportação CSV e consulta por período. |
| **Categorização** | 14 categorias com sugestão automática e grau de confiança. As correções podem virar regras pessoais. |
| **Transferências** | Separa transferências entre contas próprias e aplicações/resgates do consumo. Usa palavras-chave, o nome do titular e o casamento de valores entre contas. |
| **Análise e gráficos** | Receitas, despesas, resultado mensal, fixas × variáveis, recorrentes, comparativo entre meses, alterações relevantes e indicadores de organização financeira. Gráficos SVG interativos com tooltips, legendas e valores em reais. |
| **Indicadores** | Selic, CDI, IPCA, IGP-M, dólar e euro do Banco Central (SGS, dados abertos). Cada um tem explicação, fonte, data, periodicidade, limitações e o impacto no padrão de gastos da pessoa. |
| **Relatórios** | Resumo mensal, entradas e saídas, categorias, comparativo, recorrentes e histórico, em PDF e CSV, com período e origem dos dados. |
| **Privacidade (LGPD)** | Arquivos cifrados, isolamento por usuário, exportação de todos os dados, exclusão de documentos e da conta, e retenção configurável. |

## Rodar localmente

Requisitos: Python 3.12 ou mais recente e Tesseract com idioma português (`tesseract-ocr-por`).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
flask --app app run            # http://127.0.0.1:5000
python -m pytest               # testes
```

Em desenvolvimento, as chaves são geradas sozinhas em `instance/` (pasta fora do Git). Para publicar sem custo, veja [`docs/DEPLOY.md`](docs/DEPLOY.md).

## Documentação

- [Arquitetura e decisões técnicas](docs/ARQUITETURA.md)
- [Segurança e LGPD](docs/SEGURANCA_LGPD.md)
- [Indicadores econômicos: fontes e cálculos](docs/INDICADORES.md)
- [Publicação e hospedagem](docs/DEPLOY.md)
- [Testes](docs/TESTES.md)

## Situação das integrações

| Integração | Situação |
|---|---|
| Importação de arquivos | **Funcional** |
| Banco Central (SGS) | **Funcional.** API pública, sem credencial. |
| Open Finance | **Não contratado.** Exige instituição autorizada e consentimento. O app informa isso ao usuário. |
| IA generativa (opcional) | **Desligada.** Depende de chave de API paga e o orçamento é R$ 0. O motor de regras gera o resumo e as explicações. |
| Hospedagem | **PythonAnywhere gratuito**, sem cartão (ver [`docs/DEPLOY.md`](docs/DEPLOY.md)) |
| Cotações de bolsa | **Não incluídas.** Dependem de provedor com licença de redistribuição. |

## Créditos de terceiros

- Fonte **DM Sans** — SIL Open Font License (`app/static/fonts/OFL-DMSans.txt`).
- Ícones **Lucide** — licença ISC.
- Dados econômicos — Banco Central do Brasil, licença ODbL.
