"""Geradores de extratos SINTÉTICOS usados apenas nos testes automatizados.

Nenhum destes arquivos representa dados reais e eles não são usados pela aplicação.
Os valores são escolhidos para que os totais esperados sejam conhecidos e
conferíveis à mão (ver comentários de cada fixture).
"""
from __future__ import annotations

import io

# --------------------------------------------------------------- OFX (SGML 1.x)
# Entradas: 5.000,00 (salário)  | Saídas: 1.800,00 + 54,90 + 39,90 + 120,35 + 1.000,00 (aplicação)
# Totais esperados (sem aplicação): entradas 5.000,00; saídas 2.015,15; aplicação 1.000,00 fora.
OFX_V1 = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20261031120000[-3:BRT]<LANGUAGE>POR<FI><ORG>Banco Teste<FID>999</FI></SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<STMTRS><CURDEF>BRL<BANKACCTFROM><BANKID>999<ACCTID>12345-6<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20261001<DTEND>20261031
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261005120000[-3:BRT]<TRNAMT>5000.00<FITID>A001<MEMO>CRED SALARIO EMPRESA TESTE LTDA</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261006<TRNAMT>-1800.00<FITID>A002<MEMO>PAGTO ALUGUEL IMOBILIARIA TESTE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261008<TRNAMT>-54.90<FITID>A003<MEMO>NETFLIX.COM</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261010<TRNAMT>-39.90<FITID>A004<MEMO>TAR PACOTE SERVICOS</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261015<TRNAMT>-120.35<FITID>A005<MEMO>COMPRA CARTAO DEB SUPERMERCADO EXEMPLO</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261020<TRNAMT>-1000.00<FITID>A006<MEMO>APLICACAO CDB DI</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>2984.85<DTASOF>20261031</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

# Mesmo banco, mês seguinte (para recorrência e comparação).
# Entradas 5.000,00; saídas 1.800,00 + 54,90 + 39,90 + 310,10 = 2.204,90
OFX_V1_NOV = OFX_V1.replace("20261001", "20261101").replace("20261031", "20261130").replace(
    "<BANKTRANLIST><DTSTART>20261101<DTEND>20261130", "<BANKTRANLIST><DTSTART>20261101<DTEND>20261130"
)
OFX_V1_NOV = OFX_V1_NOV.replace("202610", "202611").replace("<FITID>A0", "<FITID>B0")
OFX_V1_NOV = OFX_V1_NOV.replace("<TRNAMT>-120.35", "<TRNAMT>-310.10").replace(
    "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261120<TRNAMT>-1000.00<FITID>B006<MEMO>APLICACAO CDB DI</STMTTRN>\n", ""
).replace("<BALAMT>2984.85", "<BALAMT>5779.95")

# --------------------------------------------------------------- OFX 2.x (XML)
OFX_V2 = """<?xml version="1.0" encoding="UTF-8"?>
<?OFX OFXHEADER="200" VERSION="211" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>BRL</CURDEF>
<BANKACCTFROM><BANKID>777</BANKID><ACCTID>98765-0</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM>
<BANKTRANLIST><DTSTART>20261001</DTSTART><DTEND>20261031</DTEND>
<STMTTRN><TRNTYPE>CREDIT</TRNTYPE><DTPOSTED>20261003</DTPOSTED><TRNAMT>250.00</TRNAMT><FITID>X1</FITID><NAME>PIX RECEBIDO</NAME><MEMO>FULANO DE TAL</MEMO></STMTTRN>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20261004</DTPOSTED><TRNAMT>-32.50</TRNAMT><FITID>X2</FITID><NAME>UBER TRIP</NAME></STMTTRN>
</BANKTRANLIST><LEDGERBAL><BALAMT>1217.50</BALAMT><DTASOF>20261031</DTASOF></LEDGERBAL></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

# --------------------------------------------------------------- CSV estilo banco brasileiro
# Separador ";", decimal ",", linhas de saldo informativas que NÃO podem ser contadas.
# Entradas: 3.200,00 + 150,00 = 3.350,00 | Saídas: 89,90 + 1.234,56 + 45,00 = 1.369,46
CSV_BR = """Extrato de conta corrente
Banco Exemplo S.A.;Agência 0001;Conta 55555-1
Data;Lançamento;Valor (R$);Saldo (R$)
01/10/2026;SALDO ANTERIOR;;1.000,00
02/10/2026;PIX RECEBIDO JOAO DA SILVA;3.200,00;4.200,00
03/10/2026;COMPRA CARTAO DEB IFOOD *RESTAURANTE;-89,90;4.110,10
05/10/2026;PAGTO BOLETO ESCOLA ABC;-1.234,56;2.875,54
07/10/2026;ESTORNO COMPRA LOJA X;150,00;3.025,54
09/10/2026;UBER *TRIP;-45,00;2.980,54
09/10/2026;SALDO DO DIA;;2.980,54
"""

# CSV com colunas de crédito/débito separadas e decimal com ponto.
# Entradas: 1000.00 | Saídas: 200.00 + 15.50 = 215.50
CSV_CD = """date,description,credit,debit,balance
2026-10-01,DEPOSITO,1000.00,,1000.00
2026-10-02,FARMACIA POPULAR,,200.00,800.00
2026-10-03,PADARIA CENTRAL,,15.50,784.50
"""


def xlsx_bytes() -> bytes:
    """Planilha com datas e números nativos do Excel.
    Entradas: 2.500,00 | Saídas: 99,90 + 300,00 = 399,90"""
    from datetime import datetime

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Extrato"
    ws.append(["Extrato exportado"])
    ws.append([])
    ws.append(["Data", "Histórico", "Valor"])
    ws.append([datetime(2026, 10, 1), "SALARIO", 2500])
    ws.append([datetime(2026, 10, 2), "SPOTIFY", -99.9])
    ws.append([datetime(2026, 10, 4), "POSTO SHELL", -300.0])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


PDF_LINES = [
    "EXTRATO DE CONTA CORRENTE",
    "Banco Exemplo  Agência 0001  Conta corrente: 77777-7",
    "Período: 01/10/2026 a 31/10/2026",
    "Data       Histórico                                Valor        Saldo",
    "01/10      SALDO ANTERIOR                                       1.500,00",
    "02/10      PIX RECEBIDO MARIA                     800,00       2.300,00",
    "04/10      COMPRA SUPERMERCADO BOM                212,40       2.087,60",
    "06/10      TARIFA PACOTE SERVICOS                  29,90       2.057,70",
    "08/10      PAGAMENTO CONTA ENERGIA ENEL           187,33       1.870,37",
    "31/10      SALDO FINAL                                         1.870,37",
]
# Sem sinal explícito: o sinal precisa vir da variação de saldo.
# Entradas: 800,00 | Saídas: 212,40 + 29,90 + 187,33 = 429,63


def pdf_text_bytes(lines=PDF_LINES) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Courier", 10)
    y = 800
    for line in lines:
        c.drawString(40, y, line)
        y -= 18
    c.save()
    return buf.getvalue()


def pdf_scanned_bytes(lines=PDF_LINES) -> bytes:
    """PDF só com imagem (simula documento digitalizado)."""
    import pypdfium2 as pdfium
    from PIL import Image
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    doc = pdfium.PdfDocument(pdf_text_bytes(lines))
    img = doc[0].render(scale=300 / 72).to_pil().convert("L")
    doc.close()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawImage(ImageReader(img), 0, 0, width=A4[0], height=A4[1])
    c.save()
    assert isinstance(img, Image.Image)
    return buf.getvalue()
