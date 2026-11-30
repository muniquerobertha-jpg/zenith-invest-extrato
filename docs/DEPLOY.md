# Publicação com custo zero

**Orçamento: R$ 0,00.** Nenhum serviço desta página pede cartão. A IA paga, o Open Finance e os discos pagos ficam desligados.

## Escolha: PythonAnywhere — plano gratuito "Beginner"

Comparação feita em novembro de 2026, considerando o que o Zenith precisa: Python/Flask, **armazenamento persistente e privado** para o banco SQLite e os extratos cifrados, e OCR.

| Serviço | Cartão? | Guarda dados? | Veredito |
|---|---|---|---|
| **PythonAnywhere (gratuito)** | Não | **Sim:** disco privado persistente de 512 MB | **Escolhido** |
| Render (gratuito) | Não | **Não:** sistema de arquivos temporário; o Postgres grátis expira em 30 dias | Perderia os dados dos usuários |
| Koyeb | **Sim** (pré-autorização) desde fev/2026 | — | Descartado |
| Hugging Face Spaces | Docker passou a exigir plano pago | Disco temporário | Descartado |
| Fly.io, Railway, Google Cloud, Oracle | Exigem cartão ou crédito pago | — | Descartados |

### Limitações reais do PythonAnywhere gratuito e como o Zenith lida com elas

| Limitação | Efeito no Zenith |
|---|---|
| 1 web app, que **expira após 1 mês sem renovação** | A responsável precisa entrar no painel uma vez por mês e clicar em *"Run until 1 month from today"*. **Não gera cobrança.** |
| 512 MB de disco | Código, dependências e dados cabem. Limites de envio reduzidos: 5 MB por arquivo e 30 dias de retenção dos originais. |
| CPU diária limitada (ao estourar, fica mais lento, sem cobrança) | OCR limitado a 5 páginas por PDF digitalizado. OFX, CSV, XLSX e PDF com texto funcionam normalmente. |
| Acesso externo só para sites da lista de permissão | A API do Banco Central (`api.bcb.gov.br`) precisa estar na lista. Se não estiver, peça a inclusão (gratuita) no formulário *Allow List Request*. Até lá, a tela de indicadores mostra "Indisponível", sem inventar valores. |
| Sem Docker e sem instalar pacotes do sistema | O Tesseract já vem instalado no servidor. O modelo de português vai junto no projeto (`app/importers/tessdata`), caso o idioma não esteja instalado. |
| Contas novas (desde jan/2026) não têm MySQL nem tarefas agendadas | O Zenith usa SQLite, e a limpeza de retenção roda dentro das próprias requisições. Não faz falta. |
| Sem domínio próprio | Endereço: `https://USUARIO.pythonanywhere.com` (HTTPS incluído). |

## Passo a passo (exige sua conta; nada aqui gera cobrança)

1. Crie a conta gratuita *Beginner* em pythonanywhere.com, **sem informar cartão**.
2. Em **Consoles → Bash**:
   ```bash
   git clone https://github.com/muniquerobertha-jpg/zenith-invest-extrato.git zenith-invest
   cd zenith-invest
   python3.13 -m venv ~/.venvs/zenith && source ~/.venvs/zenith/bin/activate
   pip install -r requirements.txt
   python deploy/criar_segredos.py      # cria ~/.zenith.env (permissão 600) e ~/zenith-dados (700)
   ```
3. Em **Web → Add a new web app → Manual configuration → Python 3.13**:
   - *Virtualenv*: `/home/USUARIO/.venvs/zenith`
   - *WSGI configuration file*: substitua o conteúdo pelo de `deploy/pythonanywhere_wsgi.py`, trocando `SEU_USUARIO`.
   - *Static files*: URL `/static/` → `/home/USUARIO/zenith-invest/app/static/`
   - Ative **Force HTTPS** e clique em **Reload**.
4. Abra `https://USUARIO.pythonanywhere.com/saude`. A resposta deve ser `{"status":"ok"}`.
5. Opcional e gratuito: peça a inclusão de `api.bcb.gov.br` na lista de permissão, informando a documentação: <https://dadosabertos.bcb.gov.br>.

> ⚠️ **Guarde uma cópia da `ZENITH_FILE_KEY`** (arquivo `~/.zenith.env`). Sem ela, os arquivos originais já enviados não podem ser decifrados. Os lançamentos extraídos não dependem dela.

## Onde ficam os dados

- **Pasta privada da conta** (`/home/USUARIO/zenith-dados`, permissão 700):
  - banco SQLite com permissão 600;
  - extratos originais cifrados.
- **Nada fica em armazenamento público nem temporário.**
- **O GitHub recebe só o código.** O `.gitignore` bloqueia `.env`, `instance/` e arquivos `.sqlite3`.

## Integração contínua (gratuita)

Em repositórios públicos, o GitHub Actions é gratuito com os runners padrão. O workflow `.github/workflows/ci.yml` roda os testes e o build Docker a cada envio.

## Demonstração local (alternativa sem internet, também gratuita)

```bash
pip install -r requirements.txt
flask --app app run      # http://127.0.0.1:5000
```

Ou com Docker: `docker build -t zenith-invest . && docker run -p 8000:8000 -v zenith-dados:/data -e ZENITH_SECRET_KEY=... -e ZENITH_FILE_KEY=... -e ZENITH_SECURE_COOKIES=0 zenith-invest`.

## Operação

- Uma vez por mês: renovar o web app no painel do PythonAnywhere (gratuito).
- Backup: baixar `~/zenith-dados/zenith.sqlite3` e guardar a `ZENITH_FILE_KEY` junto, em local seguro.
- Limpeza manual de originais vencidos (opcional): `flask --app app purge`.
