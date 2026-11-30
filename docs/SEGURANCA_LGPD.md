# Segurança e LGPD

| Requisito | Como foi implementado | Onde |
|---|---|---|
| Autenticação segura | Senha com scrypt, política mínima (10+ caracteres, letras e números), mensagem genérica de erro e tempo constante para e-mail inexistente | `security.py`, `routes/auth.py` |
| Força bruta | Até 8 falhas por e-mail (24 por IP) em 15 minutos; depois, HTTP 429 | `security.too_many_attempts` |
| Sessão | Cookie assinado, HttpOnly, SameSite=Lax, Secure em produção, expira em 120 min. Trocar a senha encerra as outras sessões (`session_version`) | `config.py`, `security.py` |
| CSRF | Token por sessão exigido em todo POST, comparado em tempo constante | `security.check_csrf` |
| Controle de acesso e isolamento | Toda consulta filtra por `user_id`. Recurso de outra pessoa responde 404 | rotas e `finance/*` — `tests/test_import_flow.py::test_user_isolation` |
| Proteção de rotas | `login_required` em toda a área privada | `security.login_required` |
| Redirecionamento aberto | `next` aceita só caminhos internos | `routes/auth._safe_next` |
| Validação de entradas | Tamanhos máximos, categorias numa lista fechada, datas ISO e valores via `Decimal` | rotas |
| Arquivos maliciosos | Assinatura real exigida e coerente com a extensão. Recusa: executáveis, .xls antigo, HTML, ZIP que não seja planilha, XLSX com macro, planilha com descompressão acima de 200 MB e PDF com senha. Limites de linhas, páginas e páginas com OCR | `importers/__init__.py`, `tabular.py`, `pdf.py` |
| Limite de upload | 10 MB (configurável). HTTP 413 com mensagem clara | `config.MAX_CONTENT_LENGTH` |
| Armazenamento privado | Arquivos cifrados com Fernet, nome aleatório, pasta 0700, fora de `/static`, proteção contra *path traversal* | `storage.py` |
| Criptografia em trânsito | HTTPS da hospedagem, HSTS e cookies Secure | `apply_security_headers` |
| Cabeçalhos | CSP com nonce (sem script inline), `frame-ancestors 'none'`, nosniff, Referrer-Policy, Permissions-Policy e `Cache-Control: no-store` na área logada | `security.apply_security_headers` |
| Banco de dados no disco | SQLite com permissão 600, pasta de dados 700 e `umask 077`. A linha original completa de cada lançamento (coluna `raw`) é cifrada com Fernet. Descrição, data e valor ficam legíveis para o próprio servidor, porque são necessários para pesquisa, filtros e somas. Esses campos ficam protegidos pelo isolamento da conta na hospedagem e pelas permissões de arquivo | `db.init_db`, `storage.encrypt_text` |
| Segredos fora do código | Só por variáveis de ambiente. A produção não sobe sem eles. `.env` fica no `.gitignore` | `config.py`, `app/__init__.py` |
| Chaves de API | Ficam só no servidor. O frontend nunca as recebe | `ai.py` |
| Logs | Filtro que remove valores em R$ e e-mails. O log de acesso registra só método, caminho (sem query) e status. A auditoria guarda só o nome da ação | `RedactingFilter`, `gunicorn.conf.py`, `db.audit` |
| CSV seguro | Proteção contra injeção de fórmula ao abrir em planilhas | `reports._safe_cell` |
| Senha bancária | Nunca solicitada. O aviso aparece na importação, na ajuda e no painel vazio | templates |

## LGPD

- **Base legal**: consentimento explícito no cadastro, com data e versão registradas (`consent_at`, `consent_version`), mais a execução do serviço pedido pela pessoa.
- **Minimização**: só os dados do extrato e do cadastro. Nada de credenciais bancárias.
- **Direitos do titular** (Perfil e privacidade):
  - acesso e portabilidade: ZIP com JSON e CSV;
  - correção: nome, categorias e lançamentos;
  - exclusão: de documento, de lançamento ou da conta inteira, com remoção física dos arquivos.
- **Retenção**:
  - o arquivo original é apagado após 90 dias (padrão) ou no prazo escolhido: imediatamente, 30 dias, 90 dias ou 1 ano;
  - a limpeza roda sozinha a cada 6 horas e também pelo comando `flask --app app purge`;
  - os dados extraídos ficam até a pessoa excluí-los.
- **Compartilhamento**: nenhum para publicidade. A consulta ao Banco Central não envia dados pessoais. A IA opcional recebe só frases agregadas.

## Open Finance

A conexão automática com contas bancárias só pode ser feita por instituição autorizada pelo Banco Central, com consentimento do titular. **Essa integração não está contratada.** A aplicação diz isso ao usuário e mantém a importação de arquivos como funcionalidade principal.
