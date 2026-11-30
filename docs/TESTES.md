# Testes

```bash
pip install -r requirements-dev.txt
python -m pytest
```

| Arquivo | O que cobre |
|---|---|
| `test_money.py` | Conversão de valores (formato brasileiro, internacional, sinais D/C, parênteses), formatação em R$, percentuais e ausência de erro de float |
| `test_importers.py` | OFX 1.x e 2.x, CSV brasileiro com linhas de saldo, CSV crédito/débito, XLSX, PDF com texto (sinal pelo saldo), PDF digitalizado (OCR), virada de ano, valor ilegível sinalizado, documentos inválidos e maliciosos, macros, limites |
| `test_auth_security.py` | Cadastro, login, logout, política de senha, hash, CSRF, bloqueio por força bruta, redirecionamento aberto, rotas protegidas, cabeçalhos (CSP com nonce), cookie, encerramento de sessões, logs sem dados financeiros, limite de upload |
| `test_import_flow.py` | Fluxo completo envio → revisão → confirmação → painel com totais conhecidos; arquivo repetido; duplicidade entre extratos; correções e bloqueios na revisão; os 4 formatos via web; criptografia em disco; descarte; recorrência e comparação entre meses; transferências entre contas; regra a partir de correção; filtros, ordenação e exportação; **isolamento entre usuários**; exportação e exclusão LGPD; retenção |
| `test_analytics_reports.py` | Totais, meses, categorias, recorrência, comparativo, fixas × variáveis e indicadores de organização com casos conferidos à mão; categorização; simplificação; os 6 relatórios em PDF e CSV com valores conferidos; injeção de fórmula; matemática dos indicadores; cache e falha do SGS; validação da IA |
| `test_production.py` | Exigência de segredos em produção, HSTS, derivação da chave de arquivos, *path traversal*, marcação responsiva |
| `test_review_fixes.py` | Correções da revisão pré-publicação: banco e pasta de dados privados (600/700), linha original cifrada no banco, nome de arquivo com acento, limite de tempo do OCR |
| `test_responsive_e2e.py` | Navegador real (Chromium) em 390, 768 e 1440 px: todas as telas sem rolagem horizontal, sem erros de JavaScript e com gráficos desenhados |

Os arquivos de extrato usados nos testes são **sintéticos**, gerados em `tests/fixtures_factory.py`, e não são usados pela aplicação. Os valores foram escolhidos para que os totais esperados possam ser conferidos à mão.
