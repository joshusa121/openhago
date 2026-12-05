"""Publish one complete run with an atomic directory rename (Q5)."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import tempfile

from .payroll import CODES, VERSION, serializable
from .withholding import CalculationError
from .payroll_history import reserve_revision
from .payslip import write_payslips
from .tool_results import default_output, write_taxos_result


def json_text(value):
    return json.dumps(serializable(value), ensure_ascii=False, sort_keys=True)


def evidence_rows(result):
    """One output amount -> this row -> input cells; JSON preserves exact fractions."""
    evidence = []
    for emp in result.audit["employees"]:
        employee = emp["employee"]
        payments = [p for p in result.normalized if p["employee"] == employee]
        for field, amount in emp["result"].items():
            if type(amount) is not int:
                continue
            detail = {"before": amount, "after": amount, "operation": "입력/정수 합계 (절사 없음)"}
            rule, month, effective, sources = "R7/R8/3.1", result.month, "2026-01-01", result.audit["rules"]["R7"]
            refs = [emp["source"]] + [p["source"] for p in payments]
            if field in CODES:
                refs = [p["source"] for p in payments if p["code"] == field]
                detail["operation"] = "지급 원자료 금액; 없는 코드는 0"
            elif field in ("소득세", "지방소득세", "조회 월급여액", "가족 수", "자녀 수", "비율"):
                rule, sources = "R1/R2/R8", [emp["tax"]["source_url"]] + result.audit["rules"]["R1"]
                if field == "지방소득세":
                    sources += result.audit["rules"]["R2"]
                effective = emp["tax"]["version"] + "-01"
                detail = emp["tax"]
            elif field.startswith(tuple(emp["insurance"])):
                kind = next(k for k in emp["insurance"] if field.startswith(k))
                detail = emp["insurance"][kind]
                rule, month = detail["rule"], detail["month"]
                effective, sources = detail["effective"], detail["sources"]
            elif field == "A01 포함 지급액":
                rule, sources = "5장 A01", result.audit["rules"]["A01"]
                effective = "U14 미확인" if result.month < "2026-06" else "2026-05-22 서식"
                detail["operation"] = "sum(지급액 - 자가운전 비과세분); D01 제외"
            elif field == "공제 계":
                detail["operation"] = "소득세+지방소득세+국민연금+건강보험+장기요양+고용보험+기타공제액"
            elif field == "차인지급액":
                detail["operation"] = "지급액 계-공제 계"
            elif field == "기타공제액":
                detail["operation"] = "-D01"
            elif field in ("과세 지급액", "비과세 지급액", "지급액 계"):
                detail.update({"operation": "정규화 지급 항목의 합계; D01 제외",
                               "payments": [{k: v for k, v in p.items() if k != "input"} for p in payments]})
            evidence.append({"검증 상태": result.status, "사번": employee, "항목": field, "금액": amount,
                             "규칙": rule, "적용월": month, "시행일": effective,
                             "원자료 셀": json_text(refs), "계산 단계": json_text(detail),
                             "출처 URL": "\n".join(sources), "규칙 버전": VERSION})
    for label, values in (("급여대장 합계", result.totals), ("A01", result.a01), ("지방세 참고", result.local)):
        for field, amount in values.items():
            if type(amount) is not int:
                continue
            source_field = field
            if label == "A01":
                source_field = {"④ 인원": "지급액 계", "⑤ 총지급액": "A01 포함 지급액",
                                "⑥ 소득세 등": "소득세"}[field]
            elif label == "지방세 참고":
                source_field = "지방소득세"
            # Total -> employee amount trace -> original input cells (Q2).
            # Repeating every roster cell here both hid the contributing amount
            # and exceeded Excel's cell limit for ordinary 100-person payrolls.
            # A selector keeps the total trace bounded as headcount grows. Each
            # selected employee trace retains the full, exact source-cell list.
            refs = [{"참조": "계산근거", "사번 조건": "합계 제외", "항목": source_field,
                     "사원 수": len(result.ledger)}]
            evidence.append({"검증 상태": result.status, "사번": "합계", "항목": f"{label}: {field}", "금액": amount,
                             "규칙": "3.1/5장", "적용월": result.month, "시행일": "문서 2026-12-01 확인",
                             "원자료 셀": json_text(refs),
                             "계산 단계": ("양수 지급 사원 고유 수" if label == "A01" and field == "④ 인원"
                                           else f"계산근거의 사원별 '{source_field}' 금액 합계"),
                             "출처 URL": "\n".join(result.audit["rules"]["A01"]), "규칙 버전": VERSION})
    return evidence


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_workbook(path, tables, status):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    book = Workbook()
    book.remove(book.active)
    for name, rows in tables.items():
        sheet = book.create_sheet(name)
        headers = list(rows[0])
        for record in rows:
            for field, value in record.items():
                if isinstance(value, str) and len(value) > 32767:
                    raise CalculationError(f"{name}/{field}: Excel 셀 최대 길이 32767자 초과")
        # All amounts are Python-calculated final values, never Excel floats/formulas.
        sheet.append([status + " / 초안 / 단위: 원"])
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(5, len(headers)))
        sheet.cell(1, 1).font = Font(name="맑은 고딕", size=12, bold=True, color="9C0006")
        sheet.row_dimensions[1].height = 26
        sheet.append(headers)
        for record in rows:
            sheet.append([record.get(h, "") for h in headers])
        for cells in sheet.iter_rows(min_row=2):
            for cell in cells:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # Text beginning '=' stays text.
                cell.font = Font(name="맑은 고딕", size=11, bold=cell.row == 2)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if type(cell.value) is int:
                    cell.number_format = '#,##0;[Red](#,##0);0'
                if cell.row == 2:
                    cell.fill = PatternFill("solid", fgColor="D9E2F3")
        sheet.row_dimensions[2].height = 44
        for i, header in enumerate(headers, 1):
            width = 22 if len(header) > 8 else 18
            if header in ("검증 상태", "미확인 규칙", "규칙 버전"):
                width = 38
            if header in ("원자료 셀", "계산 단계", "입력", "한도 배분", "출처 URL", "누락 이유", "파일"):
                width = 60
            sheet.column_dimensions[get_column_letter(i)].width = width
        for i in range(3, sheet.max_row + 1):
            sheet.row_dimensions[i].height = 116 if name == "명세서목록" else 58 if name in ("계산근거", "정규화") else 44
        if name == "급여대장":
            for cell in sheet[sheet.max_row]:
                cell.font = Font(name="맑은 고딕", size=11, bold=True)
                cell.fill = PatternFill("solid", fgColor="E2F0D9")
        sheet.freeze_panes = "D3" if name == "급여대장" else "C3"
        last_filter = sheet.max_row - (1 if name == "급여대장" else 0)
        sheet.auto_filter.ref = f"A2:{get_column_letter(len(headers))}{last_filter}"
        sheet.print_title_rows = "1:2"
        sheet.sheet_view.showGridLines = False
        sheet.page_setup.orientation = "landscape"
    book.save(path)
    book.close()


def export_payroll(result, output=None, *, workplace="default", workplace_name=None):
    """Preserve each run under a workplace/month revision; publish atomically."""
    if workplace_name is not None and not isinstance(workplace_name, str):
        raise CalculationError("사업장 표시 이름: 문자열 필요")
    workplace_name = (workplace_name or "").strip()
    if output is None:
        output = default_output()
    with reserve_revision(output, result, workplace, workplace_name) as (target, history, differences):
        return _export_revision(result, target, history, differences)


def _export_revision(result, target, history, differences):
    revision = history["revision"]
    output = target.parent
    root = Path(output).resolve()
    tag = f"{result.month}_{result.status}"
    stage = Path(tempfile.mkdtemp(prefix=".openhago-", dir=root)).resolve()
    try:
        total = {k: "" for k in result.ledger[0]}
        total.update(result.totals)
        total.update({"사번": "합계", "검증 상태": result.status, "미확인 규칙": "; ".join(result.unverified),
                      "참고 안내": "; ".join(result.notes), "규칙 버전": VERSION})
        a01 = {**result.a01, "검증 상태": result.status, "규칙 버전": VERSION}
        local = {**result.local, "검증 상태": result.status, "규칙 버전": VERSION}
        audit_rows = evidence_rows(result)
        normal = [{"검증 상태": result.status, "사번": p["employee"], "코드": p["code"], "금액": p["amount"],
                   "과세": p["taxable"], "비과세": p["exempt"], "A01 포함": p["a01"],
                   "보험 지급보수": p["insurance_pay_base"], "규칙": p["rule"], "적용월": result.month,
                   "원자료 셀": json_text(p["source"]), "한도 배분": json_text(p["allocations"]),
                   "입력": json_text(p["input"])} for p in result.normalized]
        slips = write_payslips(result, stage, tag, history["workplace_name"], revision)
        # The code and original item name are shared by the ledger workbook and PDF.
        items = [{"검증 상태": result.status, "사번": p["employee"], "코드": p["code"],
                  "항목명": p["input"]["항목명"], "금액": p["amount"]} for p in result.normalized]
        tables = {"급여대장": result.ledger + [total], "A01": [a01], "지방세참고": [local],
                  "정규화": normal, "계산근거": audit_rows, "지급항목": items,
                  "명세서목록": slips, "변경이력": differences}
        for name, rows in tables.items():
            write_csv(stage / f"{tag}_{name}.csv", rows)
        write_workbook(stage / f"{tag}_급여대장.xlsx", tables, result.status)
        document = {**result.audit, "status": result.status, "amount_traces": audit_rows,
                    "history": history, "payslips": slips}
        (stage / f"{tag}_계산근거.json").write_text(
            json.dumps(serializable(document), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        (stage / f"{tag}_안내.txt").write_text(
            f"{result.status}\n초안·사람 확정 전\n규칙 버전: {VERSION}\n"
            + "\n".join(result.unverified)
            + "".join(f"\n[참고] {note}" for note in result.notes)
            + "".join(f"\n[{e['employee']}] {e['mid_month_hire_note']}"
                      for e in result.audit["employees"] if e["mid_month_hire"])
            + "\nA01 ④·⑤·⑥ 금액표만 제공. 지방소득세는 별도 참고표.\n"
              "소액 부징수 대상도 A01 ④·⑤에 포함하며, ⑥에는 부징수 적용 후 실제 소득세를 합산합니다.\n"
              "급여대장의 소득세 처리는 부징수 전 세액과 실제 공제액을 구분합니다.\n"
              "770,000원 미만은 홈택스 저급여 안내에 따라 소득세·지방소득세 0원으로 처리하며, 표의 행을 확장하지 않습니다.\n"
              "실제 위하고 대조 미실시. 신고 제출·명세서 발송 기능 없음.\n"
            + f"사업장: {history['workplace_name'] or '표시 이름 누락'} / 결과 판: {revision} / 이전 판: {history['previous']}\n"
            + f"명세서 생성 {sum(bool(s['파일']) for s in slips)}명 / 미생성 {sum(not s['파일'] for s in slips)}명\n"
              "미생성 사유는 명세서목록, 이전 판과의 금액 차이는 변경이력 참조.\n"
              "긴 계산 단계/원자료 셀의 전체 내용은 JSON 또는 CSV에서 확인.\n", encoding="utf-8")
        # Recheck protects an independently completed run on Windows and POSIX.
        if target.exists():
            raise CalculationError(f"{target}: 다른 실행이 이미 결과를 생성함")
        stage.rename(target)
        write_taxos_result(result, target, history, slips)
        return target
    finally:
        # Only remove the exact tempfile created here, within the resolved output root.
        if stage.exists() and stage.parent == root and stage.name.startswith(".openhago-"):
            shutil.rmtree(stage)
