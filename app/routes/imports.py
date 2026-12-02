import json
from datetime import date

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_file, url_for
from werkzeug.utils import secure_filename

from ..db import audit, get_db, now_iso
from ..finance import imports as svc
from ..finance.categories import CATEGORY_KEYS
from ..importers import ParseError
from ..money import AmountParseError, parse_amount
from ..security import current_user_id, login_required
from ..storage import StorageError, delete_file, load_decrypted, save_encrypted

bp = Blueprint("imports", __name__)


def _doc(uid: int, doc_id: int):
    d = get_db().execute("SELECT * FROM documents WHERE id=? AND user_id=?", (doc_id, uid)).fetchone()
    if d is None:
        abort(404)
    return d


@bp.route("/importar", methods=["GET", "POST"])
@login_required
def upload():
    uid = current_user_id()
    db = get_db()
    accounts = db.execute("SELECT id, name FROM accounts WHERE user_id=? ORDER BY name", (uid,)).fetchall()
    docs = db.execute(
        """SELECT d.*, a.name account_name,
                  (SELECT COUNT(*) FROM transactions t WHERE t.document_id=d.id) n
           FROM documents d LEFT JOIN accounts a ON a.id=d.account_id WHERE d.user_id=? ORDER BY d.id DESC LIMIT 30""",
        (uid,),
    ).fetchall()
    error = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            error = "Selecione um arquivo de extrato."
        else:
            original = f.filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
            stem = secure_filename(original.rsplit(".", 1)[0]) or "extrato"
            filename = f"{stem}.{secure_filename(ext)}" if ext else stem
            data = f.read(current_app.config["MAX_UPLOAD_MB"] * 1024 * 1024 + 1)
            if len(data) > current_app.config["MAX_UPLOAD_MB"] * 1024 * 1024:
                error = f"O arquivo passa do limite de {current_app.config['MAX_UPLOAD_MB']} MB."
            else:
                account_id = request.form.get("account_id", type=int)
                limits = {"max_rows": current_app.config["MAX_ROWS_PER_IMPORT"],
                          "max_pages": current_app.config["MAX_PDF_PAGES"],
                          "max_ocr_pages": current_app.config["MAX_OCR_PAGES"]}
                try:
                    # O usuário já foi carregado e validado pelo login_required (g.user).
                    doc_id = svc.stage_document(uid, g.user["name"], filename, data,
                                                account_id=account_id, limits=limits, store=save_encrypted)
                    audit(uid, "documento_enviado")
                    # Arquivos estruturados e sem qualquer alerta podem seguir sem revisão linha a linha.
                    # PDF/OCR, divergências, duplicidades e campos incertos permanecem na revisão.
                    if svc.can_auto_confirm(uid, doc_id):
                        svc.confirm_document(uid, doc_id)
                        audit(uid, "importacao_confirmada_automaticamente")
                        flash("Extrato lido e importado automaticamente. Todos os lançamentos passaram nas verificações.", "ok")
                        return redirect(url_for("imports.review", doc_id=doc_id))
                    return redirect(url_for("imports.review", doc_id=doc_id))
                except svc.DuplicateDocument as dup:
                    flash("Este mesmo arquivo já foi enviado antes. Abrimos a importação existente para você.", "aviso")
                    return redirect(url_for("imports.review", doc_id=dup.document_id) if dup.status == "revisao"
                                    else url_for("transactions.statement", documento=dup.document_id))
                except ParseError as exc:
                    db.rollback()
                    error = str(exc)
                except StorageError:
                    db.rollback()
                    error = "Não foi possível guardar o arquivo com segurança. Nenhum dado foi salvo."
    return render_template("app/import.html", accounts=accounts, docs=docs, error=error, active="importar"), (400 if error else 200)


@bp.route("/importar/<int:doc_id>", methods=["GET", "POST"])
@login_required
def review(doc_id: int):
    uid = current_user_id()
    db = get_db()
    doc = _doc(uid, doc_id)
    if doc["status"] == "confirmado":
        return _done_page(uid, doc)
    if doc["status"] != "revisao":
        return redirect(url_for("transactions.statement", documento=doc_id))
    if request.method == "POST":
        changed = _apply_review_form(uid, doc_id)
        flash(f"Revisão salva ({changed} alteração(ões)).", "ok")
        if request.form.get("next") == "confirm":
            return _confirm(uid, doc_id)
        return redirect(url_for("imports.review", doc_id=doc_id))
    rows = db.execute("SELECT * FROM transactions WHERE user_id=? AND document_id=? ORDER BY id", (uid, doc_id)).fetchall()
    rows = [dict(r) | {"issues_list": json.loads(r["issues"] or "[]")} for r in rows]
    included = [r for r in rows if r["include"] and r["amount_cents"] is not None]
    summary = {
        "count": len(rows),
        "included": len([r for r in rows if r["include"]]),
        "income": sum(r["amount_cents"] for r in included if r["amount_cents"] > 0 and not r["is_transfer"]),
        "expenses": -sum(r["amount_cents"] for r in included if r["amount_cents"] < 0 and not r["is_transfer"]),
        "issues": sum(1 for r in rows if r["issues_list"]),
        "dups": sum(1 for r in rows if r["duplicate_of"]),
        "low_conf": sum(1 for r in rows if (r["category_confidence"] or 0) < 0.5 and r["category_source"] == "sugestao"),
    }
    account = db.execute("SELECT * FROM accounts WHERE id=? AND user_id=?", (doc["account_id"], uid)).fetchone() if doc["account_id"] else None
    accounts = db.execute("SELECT id, name FROM accounts WHERE user_id=? ORDER BY name", (uid,)).fetchall()
    blockers = svc.review_blockers(uid, doc_id)
    recon = svc.reconcile_document(uid, doc_id)
    unparsed = json.loads(doc["unparsed"] or "[]")
    return render_template("app/review.html", doc=doc, rows=rows, summary=summary, warnings=json.loads(doc["warnings"] or "[]"),
                           account=account, accounts=accounts, blockers=blockers, recon=recon, unparsed=unparsed,
                           today=date.today().isoformat(), active="importar")


def _done_page(uid: int, doc):
    """Etapa 3 concluída: resumo do que foi registrado a partir deste documento."""
    rows = get_db().execute(
        "SELECT amount_cents, is_transfer FROM transactions WHERE user_id=? AND document_id=? AND status='confirmado'",
        (uid, doc["id"]),
    ).fetchall()
    s = {
        "count": len(rows),
        "income": sum(r["amount_cents"] for r in rows if r["amount_cents"] > 0 and not r["is_transfer"]),
        "expenses": -sum(r["amount_cents"] for r in rows if r["amount_cents"] < 0 and not r["is_transfer"]),
        "moved": sum(abs(r["amount_cents"]) for r in rows if r["is_transfer"]),
    }
    recon = json.loads(doc["reconciliation"]) if doc["reconciliation"] else None
    return render_template("app/import_done.html", doc=doc, s=s, recon=recon, active="importar")


@bp.post("/importar/<int:doc_id>/lancamento")
@login_required
def add_row(doc_id: int):
    """Inclui manualmente um lançamento durante a revisão (ex.: linha não reconhecida pelo leitor)."""
    uid = current_user_id()
    doc = _doc(uid, doc_id)
    if doc["status"] != "revisao":
        abort(400, description="Só é possível incluir lançamentos durante a revisão.")
    erros = []
    try:
        d = date.fromisoformat(request.form.get("date", ""))
    except ValueError:
        d = None
        erros.append("Informe a data do lançamento.")
    descricao = request.form.get("description", "").strip()[:200]
    if not descricao:
        erros.append("Informe a descrição.")
    try:
        valor = abs(parse_amount(request.form.get("amount", ""), decimal_hint=","))
        if valor == 0:
            raise AmountParseError("zero")
    except AmountParseError:
        valor = None
        erros.append("Informe um valor maior que zero, como 123,45.")
    tipo = request.form.get("kind")
    if tipo not in ("entrada", "saida"):
        erros.append("Escolha se é entrada ou saída.")
    if erros:
        flash(" ".join(erros), "erro")
        return redirect(url_for("imports.review", doc_id=doc_id) + "#incluir")
    svc.add_manual_row(uid, doc_id, d, descricao, valor if tipo == "entrada" else -valor,
                       request.form.get("category") or None, bool(request.form.get("transfer")))
    audit(uid, "lancamento_incluido_manual")
    flash("Lançamento incluído na revisão. Ele só entra no painel quando você confirmar a importação.", "ok")
    return redirect(url_for("imports.review", doc_id=doc_id))


def _apply_review_form(uid: int, doc_id: int) -> int:
    db = get_db()
    rows = db.execute("SELECT * FROM transactions WHERE user_id=? AND document_id=?", (uid, doc_id)).fetchall()
    changed = 0
    acc = request.form.get("account_id", type=int)
    if acc and db.execute("SELECT 1 FROM accounts WHERE id=? AND user_id=?", (acc, uid)).fetchone():
        db.execute("UPDATE documents SET account_id=? WHERE id=? AND user_id=?", (acc, doc_id, uid))
        db.execute("UPDATE transactions SET account_id=? WHERE document_id=? AND user_id=?", (acc, doc_id, uid))
    for r in rows:
        p = f"r{r['id']}_"
        if f"{p}present" not in request.form:
            continue
        updates, notes = {}, json.loads(r["issues"] or "[]")
        include = 1 if request.form.get(f"{p}include") else 0
        if include != r["include"]:
            updates["include"] = include
        c = request.form.get(f"{p}category")
        if c in CATEGORY_KEYS and c != r["category"]:
            updates.update(category=c, category_source="usuario", category_confidence=1.0)
        d = request.form.get(f"{p}date", "").strip()
        if d and d != (r["date"] or ""):
            try:
                date.fromisoformat(d)
                updates["date"] = d
                notes = [n for n in notes if "Data" not in n and "ano" not in n] + ["Data ajustada por você na revisão."]
            except ValueError:
                pass
        kind = request.form.get(f"{p}kind")
        amount_txt = request.form.get(f"{p}amount", "").strip()
        if amount_txt:
            try:
                v = abs(parse_amount(amount_txt, decimal_hint=","))
                new_amount = -v if kind == "saida" else v
                if new_amount != r["amount_cents"]:
                    updates["amount_cents"] = new_amount
                    notes = [n for n in notes if "Valor" not in n and "sinal" not in n and "entrada ou saída" not in n
                             and "Defina o tipo" not in n] + ["Valor ou tipo ajustado por você na revisão."]
            except AmountParseError:
                pass
        elif kind in ("entrada", "saida") and r["amount_cents"] is not None:
            new_amount = abs(r["amount_cents"]) * (1 if kind == "entrada" else -1)
            if new_amount != r["amount_cents"]:
                updates["amount_cents"] = new_amount
                notes = [n for n in notes if "sinal" not in n and "entrada ou saída" not in n] + ["Tipo (entrada/saída) definido por você."]
        transfer = 1 if request.form.get(f"{p}transfer") else 0
        if transfer != r["is_transfer"]:
            updates["is_transfer"] = transfer
            updates["transfer_reason"] = "Marcado por você como transferência entre suas contas." if transfer else None
        if updates:
            updates["issues"] = json.dumps(notes, ensure_ascii=False)
            updates["updated_at"] = now_iso()
            cols = ", ".join(f"{k}=?" for k in updates)
            db.execute(f"UPDATE transactions SET {cols} WHERE id=? AND user_id=?", (*updates.values(), r["id"], uid))
            changed += 1
    db.commit()
    return changed


def _confirm(uid: int, doc_id: int):
    try:
        n = svc.confirm_document(uid, doc_id)
    except ValueError as exc:
        flash(str(exc), "erro")
        return redirect(url_for("imports.review", doc_id=doc_id))
    user = get_db().execute("SELECT pref_retention_days FROM users WHERE id=?", (uid,)).fetchone()
    if user["pref_retention_days"] == 0:
        doc = _doc(uid, doc_id)
        delete_file(doc["stored_name"])
        get_db().execute("UPDATE documents SET stored_name=NULL, file_deleted_at=? WHERE id=?", (now_iso(), doc_id))
        get_db().commit()
    audit(uid, "importacao_confirmada")
    flash(f"Importação confirmada: {n} lançamento(s) agora fazem parte do seu painel.", "ok")
    return redirect(url_for("imports.review", doc_id=doc_id))


@bp.post("/importar/<int:doc_id>/confirmar")
@login_required
def confirm(doc_id: int):
    uid = current_user_id()
    _doc(uid, doc_id)
    return _confirm(uid, doc_id)


@bp.post("/importar/<int:doc_id>/excluir")
@login_required
def discard(doc_id: int):
    uid = current_user_id()
    doc = _doc(uid, doc_id)
    svc.discard_document(uid, doc_id, delete_file)
    audit(uid, "documento_excluido")
    flash("Documento e lançamentos dele foram excluídos." if doc["status"] == "confirmado" else "Importação descartada.", "ok")
    return redirect(url_for("imports.upload"))


@bp.get("/documentos/<int:doc_id>/original")
@login_required
def original(doc_id: int):
    uid = current_user_id()
    doc = _doc(uid, doc_id)
    if not doc["stored_name"]:
        flash("O arquivo original já foi apagado conforme sua política de retenção. Os dados extraídos continuam disponíveis.", "aviso")
        return redirect(url_for("imports.upload"))
    try:
        data = load_decrypted(doc["stored_name"])
    except StorageError:
        abort(404)
    import io

    audit(uid, "documento_baixado")
    mime = {"PDF": "application/pdf", "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(doc["format"], "application/octet-stream")
    return send_file(io.BytesIO(data), mimetype=mime, as_attachment=True, download_name=doc["original_name"])
