"""Identificação de formato e leitura de extratos."""
from __future__ import annotations

from .common import ParseError, ParseResult, ParsedTransaction  # noqa: F401

ALLOWED_EXT = {"ofx", "qfx", "csv", "txt", "xlsx", "pdf"}


def detect_format(filename: str, data: bytes) -> str:
    """Decide o formato pelo conteúdo real (assinatura), conferindo com a extensão.

    Recusa arquivos cujo conteúdo não corresponde à extensão.
    """
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXT:
        raise ParseError("Formato não suportado. Envie OFX, CSV, XLSX ou PDF.")
    head = data[:2048]
    if not data:
        raise ParseError("O arquivo está vazio.")
    if head.startswith(b"%PDF-"):
        if ext != "pdf":
            raise ParseError("O conteúdo do arquivo é PDF, mas a extensão não corresponde.")
        return "PDF"
    if head.startswith(b"PK\x03\x04"):
        if ext != "xlsx":
            raise ParseError("O arquivo é compactado (ZIP) e não é uma planilha XLSX.")
        return "XLSX"
    if head.startswith((b"MZ", b"\x7fELF", b"\xd0\xcf\x11\xe0", b"#!")):
        raise ParseError("Arquivo recusado por segurança: conteúdo executável ou formato antigo do Office (.xls).")
    if ext in ("pdf", "xlsx"):
        raise ParseError(f"O arquivo não tem a estrutura de um {ext.upper()} válido.")
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        # Texto Unicode (UTF-16 com BOM), comum em exportações do Excel: avalia o texto decodificado.
        try:
            head = data[:4096].decode("utf-16", errors="ignore").encode("utf-8")
        except UnicodeError as exc:  # pragma: no cover
            raise ParseError("Não foi possível ler a codificação do arquivo.") from exc
    upper = head.upper()
    if b"OFXHEADER" in upper or b"<OFX" in upper or (b"<?XML" in upper and b"OFX" in data[:8192].upper()):
        return "OFX"
    if ext in ("ofx", "qfx"):
        raise ParseError("O arquivo tem extensão OFX, mas o conteúdo não segue o padrão OFX.")
    if b"\x00" in head:
        raise ParseError("O arquivo contém dados binários e não parece ser um CSV.")
    lower = head.lower()
    if b"<script" in lower or b"<html" in lower:
        raise ParseError("O arquivo parece ser uma página web, não um extrato.")
    return "CSV"


def parse_document(filename: str, data: bytes, *, max_rows: int = 20000, max_pages: int = 60, max_ocr_pages: int = 15) -> ParseResult:
    fmt = detect_format(filename, data)
    if fmt == "OFX":
        from .ofx import parse_ofx

        return parse_ofx(data)
    if fmt == "CSV":
        from .tabular import parse_csv

        return parse_csv(data, max_rows=max_rows)
    if fmt == "XLSX":
        from .tabular import parse_xlsx

        return parse_xlsx(data, max_rows=max_rows)
    from .pdf import parse_pdf

    return parse_pdf(data, max_pages=max_pages, max_ocr_pages=max_ocr_pages)
