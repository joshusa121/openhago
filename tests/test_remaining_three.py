"""Official-source regression checks; unresolved rules remain unresolved."""
import csv
from dataclasses import replace
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from openhago import CalculationError, calculate
from openhago import payroll
from openhago.payroll import calculate_payroll, WARNING, DRAFT, EMPLOYMENT_NOTE
from openhago.payroll_output import evidence_rows, export_payroll
from openhago.withholding import WithholdingTable, LOW_WAGE_SOURCE, LOW_WAGE_NOTE


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples" / "payroll" / "official-comparison"


def one_case(tmp_path, wage=1060000, ratio=80):
    # Existing fictional F01: one family member, no children, 80% election.
    paths = []
    for name in ("employees.csv", "payments.csv"):
        with (INPUT / name).open(encoding="utf-8-sig", newline="") as stream:
            rows = [r for r in csv.DictReader(stream) if r["사번"] == "F01"]
        if name == "employees.csv":
            rows[0]["원천징수비율"] = str(ratio)
        if name == "payments.csv":
            rows = [r for r in rows if r["지급항목코드"] == "P01"]
            assert len(rows) == 1
            rows[0]["금액"] = str(wage)
        path = tmp_path / name
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        paths.append(path)
    return calculate_payroll(*paths, "2026-11")


@pytest.mark.parametrize("wage,prior,income,local,label", [
    (1060000, 830, 0, 0, "소액 부징수: 830원 → 0원"),
    (1075000, 1000, 1000, 100, "징수: 1,000원"),
    (770000, 0, 0, 0, "간이세액 0원 (소액 부징수 전)"),
])
def test_small_amount_display_and_a01_keep_zero_tax_employee(tmp_path, wage, prior, income, local, label):
    result = one_case(tmp_path, wage)
    employee = result.ledger[0]
    assert employee["소득세 처리"] == label
    assert (employee["소득세"], employee["지방소득세"]) == (income, local)
    assert result.a01 == {"귀속월": "2026-11", "코드": "A01", "④ 인원": 1,
                          "⑤ 총지급액": wage, "⑥ 소득세 등": income}
    assert result.audit["employees"][0]["tax"]["income_after_truncation"] == prior
    assert result.status == DRAFT and employee["미확인 규칙"] == ""
    assert employee["참고 안내"] == EMPLOYMENT_NOTE
    trace = next(r for r in evidence_rows(result) if r["항목"] == "소득세")
    assert "소득세법/제86조" in trace["출처 URL"]


def test_non_collection_display_survives_csv_excel_and_audit(tmp_path):
    result = one_case(tmp_path)
    output = export_payroll(result, tmp_path / "out", workplace_name="가상 소액 검증")
    with next(output.glob("*_급여대장.csv")).open(encoding="utf-8-sig", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["소득세 처리"] == "소액 부징수: 830원 → 0원"
    assert row["소득세"] == row["지방소득세"] == "0"
    book = load_workbook(next(output.glob("*.xlsx")), data_only=True)
    try:
        sheet = book["급여대장"]
        headers = [c.value for c in sheet[2]]
        assert sheet.cell(3, headers.index("소득세 처리") + 1).value == row["소득세 처리"]
        a01 = book["A01"]
        fields = [c.value for c in a01[2]]
        assert a01.cell(3, fields.index("⑥ 소득세 등") + 1).value == 0
        assert a01.cell(3, fields.index("④ 인원") + 1).value == 1
    finally:
        book.close()
    audit = json.loads(next(output.glob("*.json")).read_text(encoding="utf-8"))
    tax = audit["employees"][0]["tax"]
    assert (tax["income_after_truncation"], tax["income_tax"], tax["local_income_tax"]) == (830, 0, 0)
    notice = next(output.glob("*_안내.txt")).read_text(encoding="utf-8")
    assert "소액 부징수" in notice and "④·⑤" in notice and "⑥" in notice


@pytest.mark.parametrize("wage", [0, 1, 700000, 769999])
@pytest.mark.parametrize("day", ["2026-02-28", "2026-03-01"])
def test_unlisted_lower_wages_are_not_fabricated_as_table_rows(wage, day):
    # docs/15 found official guidance; the original Annex 2 rows stay unchanged.
    result = calculate(wage, 1, 0, day)
    assert (result.income_tax, result.local_income_tax) == (0, 0)
    assert result.table_csv_row is result.table_interval is None
    assert result.family_taxes == ()
    assert result.source_url == LOW_WAGE_SOURCE
    assert result.guidance_note == LOW_WAGE_NOTE


def test_low_wage_pipeline_records_official_guidance(tmp_path):
    result = one_case(tmp_path, 769999)
    row = result.ledger[0]
    assert (row["소득세"], row["지방소득세"]) == (0, 0)
    assert row["소득세 처리"] == LOW_WAGE_NOTE
    assert row["참고 안내"] == EMPLOYMENT_NOTE  # U7 remains unresolved.
    assert result.a01["④ 인원"] == 1 and result.a01["⑤ 총지급액"] == 769999
    assert result.a01["⑥ 소득세 등"] == 0
    assert LOW_WAGE_SOURCE in next(r for r in evidence_rows(result) if r["항목"] == "소득세")["출처 URL"]
    output = export_payroll(result, tmp_path / "out", workplace_name="가상 저급여 검증")
    audit = json.loads(next(output.glob("*.json")).read_text(encoding="utf-8"))
    tax = audit["employees"][0]["tax"]
    assert tax["table_csv_row"] is tax["table_interval"] is None
    assert tax["family_taxes"] == [] and tax["source_url"] == LOW_WAGE_SOURCE
    with next(output.glob("*_급여대장.csv")).open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.DictReader(stream))["소득세 처리"] == LOW_WAGE_NOTE
    book = load_workbook(next(output.glob("*.xlsx")), data_only=True)
    try:
        sheet = book["급여대장"]
        headers = [c.value for c in sheet[2]]
        assert sheet.cell(3, headers.index("소득세 처리") + 1).value == LOW_WAGE_NOTE
    finally:
        book.close()


def injected_table_tax(monkeypatch, amount):
    # Synthetic in-memory table cells exercise the real truncation/non-collection
    # pipeline. They are not claims about any official wage/table entry.
    table = WithholdingTable()
    table._versions = tuple(replace(version, rows=tuple(
        replace(row, taxes=(amount,) + row.taxes[1:])
        if row.lower <= 1060000 < row.upper else row
        for row in version.rows)) for version in table._versions)
    monkeypatch.setattr(payroll, "calculate", table.calculate)


@pytest.mark.parametrize("amount,truncated,income,local,label", [
    (0, 0, 0, 0, "간이세액 0원 (소액 부징수 전)"),
    (999, 990, 0, 0, "소액 부징수: 990원 → 0원"),
    (1000, 1000, 1000, 100, "징수: 1,000원"),
    (1009, 1000, 1000, 100, "징수: 1,000원"),
    (1010, 1010, 1010, 100, "징수: 1,010원"),
])
def test_injected_tax_boundaries_preserve_other_amounts(
        tmp_path, monkeypatch, amount, truncated, income, local, label):
    baseline = one_case(tmp_path)  # F01 normally has actual income/local tax 0/0.
    injected_table_tax(monkeypatch, amount)
    result = one_case(tmp_path, ratio=100)
    row = result.ledger[0]
    expected = {k: v for k, v in baseline.ledger[0].items() if type(v) is int}
    expected.update({"비율": 100, "소득세": income, "지방소득세": local,
                     "공제 계": expected["공제 계"] + income + local,
                     "차인지급액": expected["차인지급액"] - income - local})
    assert {k: v for k, v in row.items() if type(v) is int} == expected
    assert row["소득세 처리"] == label
    assert result.a01 == {**baseline.a01, "⑥ 소득세 등": income}
    assert result.local == {**baseline.local, "금액": local}
    tax = result.audit["employees"][0]["tax"]
    assert tax["income_after_truncation"] == truncated
    assert tax["small_amount_non_collection"] == (income == 0)


def test_non_collection_is_applied_before_a01_aggregation(tmp_path, monkeypatch):
    injected_table_tax(monkeypatch, 999)
    single = one_case(tmp_path, ratio=100)
    for name in ("employees.csv", "payments.csv"):
        path = tmp_path / name
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        rows += [{**row, "사번": "F02"} for row in rows]
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    result = calculate_payroll(tmp_path / "employees.csv", tmp_path / "payments.csv", "2026-11")
    assert result.a01 == {"귀속월": "2026-11", "코드": "A01", "④ 인원": 2,
                          "⑤ 총지급액": 2120000, "⑥ 소득세 등": 0}
    assert result.totals == {key: value * 2 for key, value in single.totals.items()}
