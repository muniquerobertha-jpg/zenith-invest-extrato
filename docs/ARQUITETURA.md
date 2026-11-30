# Arquitetura e decisões técnicas

## Visão geral

```
Navegador (HTML renderizado no servidor + JS só para gráficos e interações)
      │  HTTPS
      ▼
Flask (app/) ── rotas finas ──► serviços de domínio
      │                         ├─ importers/   leitura OFX, CSV, XLSX, PDF, OCR
      │                         ├─ finance/     categorias, simplificação, importação, análises, resumo
      │                         ├─ indicators/  cliente do SGS do Banco Central, com cache
      │                         └─ reports/     PDF (ReportLab) e CSV
      ├─ SQLite (instance/ ou /data)    dados estruturados
      └─ storage/ (cifrado, Fernet)      arquivos originais, fora de /static
Serviços externos: API SGS (BCB) · opcional: API de IA
```

| Camada | Escolha | Por quê |
|---|---|---|
| Frontend | Templates Jinja + CSS próprio + JS sem framework | Carrega rápido no celular e funciona com CSP restritiva. Toda a lógica financeira fica no servidor. |
| Backend | Python 3.12+ / Flask 3 | Ecossistema maduro para leitura de documentos. Código simples de auditar. |
| Banco | SQLite em modo WAL | Zero administração e um arquivo só no disco persistente. Basta para o volume do hackathon. A camada `db.py` isola o acesso, o que facilita migrar para PostgreSQL depois. |
| Autenticação | Sessão assinada do Flask + senha com scrypt | Sem dependência externa. Cookie HttpOnly, SameSite e Secure em produção. |
| Documentos | Arquivo cifrado (Fernet: AES-CBC + HMAC) com nome aleatório | Nunca fica num endereço público. Só o dono baixa, por rota autenticada. |
| Leitura | `ofx.py` e `tabular.py` próprios, openpyxl, pdfplumber | Cada formato tem regras explícitas e testadas. |
| OCR | Tesseract (`por`) via pytesseract + pypdfium2 | Código aberto e roda no próprio servidor. Os extratos não saem para serviços de terceiros. |
| Gráficos | Biblioteca SVG própria (`static/js/charts.js`) | Sem CDN, compatível com a CSP, e com tooltips, legendas, acessibilidade e responsividade. |
| Relatórios | ReportLab com a fonte DM Sans embutida | PDF com acentuação correta e identidade visual. |
| Hospedagem | PythonAnywhere gratuito (WSGI) e Docker para uso local e CI | Custo zero, sem cartão, com disco privado persistente. O Docker é usado na CI e em demonstrações locais. |

## Dinheiro sem erro de arredondamento

- Valores são **inteiros em centavos** em todo o sistema (`amount_cents`).
- A leitura usa `Decimal` (`money.parse_amount`) e aceita os formatos `1.234,56`, `1,234.56`, `(123,45)`, `10,00 D`, `10,00-` e `R$`.
- Quando o banco exporta em float (XLSX), o valor é convertido por `repr` para evitar erros como 0,1 + 0,2.
- Percentuais são calculados só na exibição.

## Regras financeiras

- **Entradas e saídas** excluem transferências entre contas próprias e aplicações/resgates. Esses valores aparecem à parte.
- **Saldo consolidado** é a soma do saldo mais recente que cada documento informa (LEDGERBAL no OFX, coluna ou linha de saldo). Sem essa informação, mostramos o *resultado do período*, sem estimar saldo.
- **Recorrência**: mesma contraparte (chave normalizada) em pelo menos 2 meses, com valor dentro de ±15% da mediana. É apresentada como hipótese.
- **Fixas × variáveis**: categorias de natureza fixa mais os gastos recorrentes. É apresentado como estimativa.
- **Transferência própria** é reconhecida por três sinais:
  - palavras como "mesma titularidade" ou "entre contas";
  - Pix ou TED com o nome do titular;
  - o mesmo valor saindo de uma conta da pessoa e entrando em outra em até 3 dias.

## Fluxo de importação

1. A rota valida a extensão, o tamanho e a assinatura real do arquivo (`detect_format`).
2. Um leitor específico gera um `ParseResult` com lançamentos, avisos, saldo e período.
3. `finance/imports.stage_document`:
   - grava o arquivo cifrado;
   - cria o documento com status `revisao`;
   - calcula a impressão digital (FITID, ou data + valor + descrição + ocorrência);
   - marca duplicidades, sugere categoria e detecta transferências.
4. O usuário revisa e corrige. Lançamentos sem data ou valor impedem a confirmação.
5. Ao confirmar, as linhas excluídas são descartadas, o status vira `confirmado` e o casamento de transferências é refeito.

## IA

O resumo e as explicações vêm de um **motor de regras** determinístico (`finance/narrative.py` e `finance/simplify.py`). Cada frase leva um selo: Calculado, Sugestão, Hipótese ou Limite dos dados.

A IA generativa (`app/ai.py`) é opcional e fica desligada sem chave. Quando ligada:

- recebe apenas as frases já calculadas;
- a resposta é descartada se citar qualquer valor em R$ que não esteja nos fatos;
- o texto aparece marcado como "Texto gerado por IA".

## Estrutura

```
app/
  __init__.py      fábrica da aplicação, cabeçalhos, erros, retenção
  config.py        configuração por variáveis de ambiente
  db.py            esquema SQLite e auditoria
  security.py      senhas, sessão, CSRF, limite de tentativas, CSP, logs
  storage.py       arquivos cifrados
  money.py         centavos e Decimal
  importers/       ofx, tabular (csv/xlsx), pdf (texto + OCR), detecção
  finance/         categories, simplify, imports, analytics, narrative
  indicators/      SGS/BCB
  reports/         PDF e CSV
  routes/          public, auth, app_pages, imports, transactions, analysis, indicators, reports
  templates/ static/
tests/             testes unitários, de integração e e2e
```
