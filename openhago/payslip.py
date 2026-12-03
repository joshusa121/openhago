"""Human-readable statements, using ledger amounts without recalculation."""
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


FONT = "OpenHagoNanumGothic"
DEDUCTIONS = ("소득세", "지방소득세", "국민연금", "건강보험", "장기요양", "고용보험", "기타공제액")


def register_font():
    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT, str(Path(__file__).with_name("fonts") / "NanumGothic-Regular.ttf")))
    return pdfmetrics.getFont(FONT)


def missing_methods(payments):
    errors = []
    for payment in payments:
        values = payment["input"]
        mode = values["계산유형"]
        if mode == "고정":
            continue
        for field in ("출근일수" if mode == "일수" else "근로시간", "단가", "계산식"):
            if not values.get(field, "").strip():
                source = payment["source"]
                errors.append(f"{payment['code']} {values['항목명']}: {field} 누락 "
                              f"({source['file']} [{source['sheet']}] {source['row']}행)")
    return errors


def statement_texts(record, payments, workplace, status):
    texts = [record["성명"], record["사번"], record["부서"], record["규칙 버전"], workplace, status]
    for payment in payments:
        values = payment["input"]
        texts.extend(values.get(k, "") for k in ("항목명", "출근일수", "근로시간", "단가", "계산식"))
    return texts


def write_payslips(result, stage, tag, workplace, revision):
    font = register_font()
    rows = []
    for ordinal, record in enumerate(result.ledger, 1):
        eid = record["사번"]
        payments = [p for p in result.normalized if p["employee"] == eid]
        errors = missing_methods(payments)
        if not workplace:
            errors.append("사업장 표시 이름 누락 (--workplace-name)")
        unsupported = sorted({c for text in statement_texts(record, payments, workplace, result.status)
                              for c in text if not c.isspace() and ord(c) not in font.face.charToGlyph})
        if unsupported:
            errors.append("동봉 글꼴 미지원 문자: " + " ".join(f"U+{ord(c):04X}" for c in unsupported))
        # IDs are case-sensitive in the input. A sequence prevents S001/s001
        # from overwriting one another on a case-insensitive filesystem.
        filename = "" if errors else f"{tag}_{ordinal:06d}_{eid}_급여명세서.pdf"
        if filename:
            write_statement(stage / filename, result, record, payments, workplace, revision)
        rows.append({"검증 상태": result.status, "사업장": workplace, "귀속월": result.month,
                     "결과 판": revision, "사번": eid, "성명": record["성명"],
                     "생성 상태": "미생성" if errors else "생성·초안", "누락 이유": "; ".join(errors),
                     "파일": filename, "지급액 계": record["지급액 계"], "공제 계": record["공제 계"],
                     "차인지급액": record["차인지급액"], "규칙 버전": record["규칙 버전"]})
    return rows


def write_statement(path, result, record, payments, workplace, revision):
    register_font()
    body = ParagraphStyle("body", fontName=FONT, fontSize=9, leading=14, wordWrap="CJK")
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=12)
    heading = ParagraphStyle("heading", parent=body, fontSize=12, leading=19, spaceBefore=10, spaceAfter=5)
    right = ParagraphStyle("amount", parent=body, alignment=TA_RIGHT)
    def para(text, style=body):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)
    def money(value):
        text = f"{value:,}"
        # Keep the entire won amount on one line, including the supported
        # 15-digit input limit. A wrapped final digit changes its apparent value.
        width = pdfmetrics.stringWidth(text, FONT, right.fontSize)
        style = ParagraphStyle("fitted_amount", parent=right,
                               fontSize=min(right.fontSize, right.fontSize * 92 / max(width, 1)))
        return para(text, style)
    identity = Table([[para(label, small), para(value)] for label, value in (
        ("사업장", workplace), ("성명", record["성명"]), ("사번", record["사번"]),
        ("부서", record["부서"] or "-"), ("임금 지급일", record["지급일"]))],
        colWidths=[80, 434], hAlign="LEFT", splitInRow=1)
    identity.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#E8EEF4")),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story = [para(f"{result.month} 급여명세서", ParagraphStyle("title", parent=body, fontSize=21, leading=28)),
             para(f"결과 판: {revision} / 단위: 원", small), Spacer(1, 12), identity,
             para("지급 및 공제 내역", heading)]
    wages = [(f"{p['code']} {p['input']['항목명']}", record[p['code']]) for p in payments if p['code'] != 'D01']
    deductions = [(k, record[k]) for k in DEDUCTIONS]
    other = next((p for p in payments if p['code'] == 'D01'), None)
    if other:
        deductions[-1] = (f"기타공제액 (D01 {other['input']['항목명']})", record['기타공제액'])
    data = [[para("지급 항목"), para("금액", right), para("공제 항목"), para("금액", right)]]
    for i in range(max(len(wages), len(deductions))):
        wage = wages[i] if i < len(wages) else ("", None)
        deduction = deductions[i] if i < len(deductions) else ("", None)
        data.append([para(wage[0]), money(wage[1]) if wage[1] is not None else "",
                     para(deduction[0]), money(deduction[1]) if deduction[1] is not None else ""])
    data.append([para("지급액 계 (임금 총액)"), money(record['지급액 계']), para("공제 계"), money(record['공제 계'])])
    table = Table(data, colWidths=[153, 104, 153, 104], repeatRows=1, hAlign="LEFT", splitInRow=1)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF4")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#E8EEF4")),
        ("LINEBELOW", (0, 0), (-1, -1), .4, colors.HexColor("#CBD5DF")),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    net = Table([[para("차인지급액", heading),
                  para(f"{record['차인지급액']:,} 원", ParagraphStyle("net", parent=heading, alignment=TA_RIGHT))]],
                colWidths=[257, 257], hAlign="LEFT")
    net.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.extend([table, Spacer(1, 8), net,
                  para(f"과세 지급액 {record['과세 지급액']:,} 원    비과세 지급액 {record['비과세 지급액']:,} 원", small),
                  para("계산방법", heading)])
    for payment in payments:
        values, code = payment["input"], payment["code"]
        title = f"{code} {values['항목명']}"
        if values["계산유형"] == "고정":
            detail = "고정액 (입력 금액)"
        else:
            field = "출근일수" if values["계산유형"] == "일수" else "근로시간"
            label = {"P03": "연장근로시간", "P04": "야간근로시간", "P05": "휴일근로시간"}.get(code, field)
            unit = "일" if field == "출근일수" else "시간"
            detail = f"{label} {values[field]} {unit} / 단가 {int(values['단가']):,} 원 / 계산식: {values['계산식']}"
        # Paragraphs may continue onto another page; required text is never truncated.
        story.append(para(f"{title}: {detail}", small))
    story.extend([Spacer(1, 12), para(f"규칙 버전: {record['규칙 버전']}", small),
                  para("금액은 급여대장 계산 결과와 동일. 입력 계산식은 재계산하지 않으며 적정성은 별도 확인 필요.", small),
                  para("초안·사람 확정 전 / 실제 위하고 대조 미실시 / 신고·발송 기능 없음", small)])
    doc = SimpleDocTemplate(str(path), pagesize=A4, rightMargin=40, leftMargin=40,
                            topMargin=55, bottomMargin=48, title=f"{result.month} {record['사번']} 급여명세서",
                            author="OpenHago")
    def decorate(canvas, document):
        canvas.saveState()
        canvas.setFont(FONT, 10)
        canvas.setFillColor(colors.HexColor("#A12D2D"))
        canvas.drawString(40, A4[1] - 30, result.status)
        canvas.setFillColor(colors.HexColor("#596575"))
        canvas.setFont(FONT, 8)
        canvas.drawString(40, 27, f"{result.month} / {record['사번']} / 결과 판 {revision}")
        canvas.drawRightString(A4[0] - 40, 27, f"{document.page} 쪽")
        canvas.restoreState()
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
