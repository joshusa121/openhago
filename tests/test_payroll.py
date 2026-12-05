import csv
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
from openpyxl import Workbook, load_workbook

from openhago import CalculationError
from openhago.insurance import pension, health, care, employment, ProvisionalRounding
from openhago.payroll import calculate_payroll, WARNING, DRAFT, EMPLOYMENT_NOTE
from openhago.payroll_input import EMPLOYEE_OPTIONAL, PAYMENT_OPTIONAL
from openhago.payroll_output import export_payroll
from openhago.payroll import MID_MONTH_HIRE_NOTE

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "payroll"


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows, encoding="utf-8-sig"):
    with path.open("w", encoding=encoding, newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def inputs(tmp_path):
    employees = read_csv(EXAMPLES / "employees.csv")
    payments = read_csv(EXAMPLES / "payments.csv")
    for employee in employees:
        for field in EMPLOYEE_OPTIONAL:
            employee.setdefault(field, "")
    for payment in payments:
        for field in PAYMENT_OPTIONAL:
            payment.setdefault(field, "")
    return employees, payments


def run(tmp_path, inputs, month="2026-11", **kwargs):
    employees, payments = inputs
    roster, wages = tmp_path / "employees.csv", tmp_path / "payments.csv"
    write_csv(roster, employees)
    write_csv(wages, payments)
    return calculate_payroll(roster, wages, month, **kwargs)


def one_employee(inputs):
    return inputs[0][:1], inputs[1][:2]


def test_five_fictional_employees_frozen(tmp_path, inputs):
    result = run(tmp_path, inputs)
    assert [(r["지급액 계"], r["소득세"], r["지방소득세"], r["국민연금"], r["건강보험"],
             r["장기요양"], r["고용보험"], r["공제 계"], r["차인지급액"], r["A01 포함 지급액"])
            for r in result.ledger] == [
        (3700000, 127220, 12720, 166250, 125820, 16530, 31500, 480040, 3219960, 3700000),
        (3710000, 33300, 3330, 166720, 126180, 16580, 31590, 377700, 3332300, 3710000),
        (3719000, 4210, 420, 167150, 126500, 16620, 31670, 346570, 3372430, 3719000),
        (3400001, 74350, 7430, 143001, 107855, 14170, 27009, 423815, 2976186, 3200001),
        (1170001, 0, 0, 0, 0, 0, 0, 0, 1170001, 1170001),
    ]
    expected_totals = {"지급액 계": 15699002, "과세 지급액": 14299002, "비과세 지급액": 1400000,
                       "조회 월급여액": 14299002, "소득세": 239080, "지방소득세": 23900,
                       "국민연금": 643121, "건강보험": 486355, "장기요양": 63900, "고용보험": 121769,
                       "기타공제액": 50000, "공제 계": 1628125, "차인지급액": 14070877,
                       "A01 포함 지급액": 15499002}
    assert {k: result.totals[k] for k in expected_totals} == expected_totals
    assert result.a01 == {"귀속월": "2026-11", "코드": "A01", "④ 인원": 5,
                          "⑤ 총지급액": 15499002, "⑥ 소득세 등": 239080}
    assert result.ledger[4]["검증 상태"] == DRAFT
    assert result.status == DRAFT  # U7만으로는 미확인 표시를 붙이지 않는다(2026-12-03 결정)
    assert result.unverified == [] and result.notes == [EMPLOYMENT_NOTE]
    assert all(r["참고 안내"] == (EMPLOYMENT_NOTE if r["고용보험"] > 0 else "") for r in result.ledger)
    # Independent doc 9.2 subtotal, not just the five-person golden.
    assert sum(r["A01 포함 지급액"] for r in result.ledger[:3]) == 11129000
    assert sum(r["소득세"] for r in result.ledger[:3]) == 164730
    assert sum(r["지방소득세"] for r in result.ledger[:3]) == 16470
    assert result.audit["employees"][2]["insurance"]["고용보험"]["before"] == 31671
    assert result.audit["employees"][2]["insurance"]["건강보험"]["before"] == Fraction("126508.05")


@pytest.mark.parametrize("month,base,bounded,amount", [
    ("2026-06", 6800999, 6370000, 302570), ("2026-07", 6800999, 6590000, 313020),
    ("2026-06", 0, 400000, 19000), ("2026-07", 0, 410000, 19470),
    ("2026-06", 399999, 400000, 19000), ("2026-06", 400000, 400000, 19000),
    ("2026-07", 409999, 410000, 19470), ("2026-07", 410000, 410000, 19470),
    ("2026-06", 6370000, 6370000, 302570), ("2026-06", 6371000, 6370000, 302570),
    ("2026-07", 6590000, 6590000, 313020), ("2026-07", 6591000, 6590000, 313020),
    ("2026-11", 1060999, 1060000, 50350),
])
def test_doc_9_3_pension_and_boundaries(month, base, bounded, amount):
    result = pension(base, month)
    assert (result["base"], result["after"]) == (bounded, amount)
    assert result["after_thousand_truncation"] == base // 1000 * 1000


@pytest.mark.parametrize("base,expected", [(0, 10080), (280389, 10080), (280390, 10080),
                                         (127725730, 4591730), (127725731, 4591740), (999999999, 4591740)])
def test_doc_9_3_health_limits(base, expected):
    assert health(base)["after"] == expected


def test_doc_9_3_care_october_november():
    october, november = care(71900, "2026-10"), care(71900, "2026-11")
    assert october["before"] == 9448
    assert november["before"] == Fraction("9447.66")
    assert october["after"] == november["after"] == 9440
    assert november["effective"] == "2026-11-27"


@pytest.mark.parametrize("amount,exempt,taxable", [(199999, 199999, 0), (200000, 200000, 0), (200001, 200000, 1)])
def test_doc_9_3_meal_limits(tmp_path, inputs, amount, exempt, taxable):
    inputs = one_employee(inputs)
    inputs[1][1]["금액"] = str(amount)
    result = run(tmp_path, inputs)
    assert (result.normalized[1]["exempt"], result.normalized[1]["taxable"]) == (exempt, taxable)


@pytest.mark.parametrize("table,index,field,value,error", [
    (1, 0, "사번", "MISSING", "없는 사번"),
    (1, 1, "지급항목코드", "P01", "중복"),
    (1, 1, "법적 근거", "", "필수 값 누락"),
    (1, 1, "요건 확인", "", "필수 값 누락"),
    (0, 0, "지급일", "2026-10-31", "지급월"),
    (1, 0, "귀속월", "2026-10", "귀속월"),
    (1, 0, "금액", "3500000.0", "정수"),
    (1, 0, "금액", "3,500,000", "정수"),
    (1, 0, "금액", "₩3500000", "정수"),
    (1, 0, "금액", "", "빈 칸"),
    (1, 0, "금액", "-1", "이상"),
    (0, 0, "국민연금 기준액", "", "필수 값"),
    (0, 0, "국민연금 적용월", "", "필수 값"),
    (0, 0, "건강보험 기준액", "", "필수 값"),
    (0, 0, "건강보험 적용월", "", "필수 값"),
    (0, 0, "보험월", "", "필수 값"),
    (0, 0, "공제대상자녀수", "1", "본인"),
    (0, 0, "공제대상가족수", "0", "이상"),
    (0, 0, "거주자 여부", "N", "예외"),
    (0, 0, "고용형태", "일용", "예외"),
    (0, 0, "주/종 근무지", "종", "예외"),
    (0, 0, "입사일", "2026-12-01", "말일 이후"),
    (0, 0, "퇴사일", "2026-11-30", "퇴사월"),
    (0, 0, "예외사항", "감면", "예외"),
    (0, 0, "국민연금 납부예외", "Y", "예외"),
    (0, 0, "장기요양 가입 제외", "Y", "예외"),
    (0, 0, "장기요양 경감", "Y", "예외"),
    (0, 0, "실업급여 부과 대상", "N", "예외"),
    (0, 0, "건강보험 적용월", "2026-12", "아직"),
    (0, 0, "국민연금 고지액", "-1", "이상"),
    (1, 0, "지급항목코드", "P06", "별도 명세"),
    (1, 0, "지급항목코드", "P09", "U13"),
    (1, 0, "지급항목코드", "P11", "U13"),
    (1, 0, "학자금 여부", "Y", "예외"),
    (1, 0, "특수비과세 대상", "Y", "예외"),
    (1, 0, "현금 지급", "N", "예외"),
    (1, 0, "예외사항", "소급", "예외"),
    (1, 1, "한도 집계 키", "마음대로", "법정"),
    (1, 1, "한도 유형", "연", "법정"),
    (1, 1, "적용기간", "2026-10", "불일치"),
    (1, 1, "식사 제공", "Y", "모순"),
    (1, 1, "건강보험 보수 포함", "Y", "보험 보수"),
    (1, 1, "A01 포함", "N", "법정"),
    (1, 0, "지급항목코드", "P03", "근로시간"),
    (1, 0, "표 조회 제외액", "1", "학자금"),
    (0, 0, "원천징수비율", "80", "필수 값"),
    (0, 0, "원천징수비율", "90", "80/100/120"),
])
def test_stop_reasons_with_file_row_field(tmp_path, inputs, table, index, field, value, error):
    inputs[table][index][field] = value
    with pytest.raises(CalculationError, match=error) as caught:
        run(tmp_path, inputs)
    message = str(caught.value)
    assert ("employees.csv" if table == 0 else "payments.csv") in message
    assert f"{index + 2}행" in message
    assert field in message or field in ("지급항목코드", "공제대상가족수", "원천징수비율", "한도 유형", "식사 제공")


def test_shared_legal_limit_across_codes(tmp_path, inputs):
    inputs = one_employee(inputs)
    inputs[1][1]["금액"] = "150000"
    alias = {**inputs[1][1], "지급항목코드": "P12", "금액": "150001"}
    inputs[1].append(alias)
    result = run(tmp_path, inputs)
    assert [p["exempt"] for p in result.normalized] == [0, 150000, 50000]
    assert result.ledger[0]["과세 지급액"] == 3600001
    assert result.normalized[2]["allocations"][0]["remaining_before"] == 50000


def test_unqualified_meal_is_taxable(tmp_path, inputs):
    inputs = one_employee(inputs)
    inputs[1][1].update({"요건 확인": "N", "식사 제공": "Y"})
    result = run(tmp_path, inputs)
    assert result.ledger[0]["비과세 지급액"] == 0
    assert result.ledger[0]["조회 월급여액"] == 3700000


def test_car_only_exempt_part_excluded_from_a01(tmp_path, inputs):
    result = run(tmp_path, inputs)
    car = next(p for p in result.normalized if p["code"] == "P08")
    assert (car["exempt"], car["taxable"], car["a01"]) == (200000, 1, 1)
    d = result.ledger[3]
    assert d["조회 월급여액"] == 3000001  # D01 and insurance never reduce W.
    assert d["기타공제액"] == 50000


def test_childcare_per_child_not_per_code(tmp_path, inputs):
    child = inputs[1][-1]
    alias = {**child, "지급항목코드": "P12", "금액": "100000",
             "보육자녀내역": '[{"id":"C1","birth_date":"2021-01-01","amount":100000}]'}
    inputs[1].append(alias)
    result = run(tmp_path, inputs)
    assert result.normalized[-1]["exempt"] == 0
    assert result.ledger[-1]["비과세 지급액"] == 400000
    assert result.ledger[-1]["과세 지급액"] == 870001


@pytest.mark.parametrize("child_data", [
    '[{"id":"C1","birth_date":"2019-01-01","amount":400001}]',
    '[{"id":"C1","birth_date":"2026-01-02","amount":400001}]',
    '[{"id":"C1","birth_date":"2021-01-01","amount":400000}]',
    '[{"id":"C1","birth_date":"2021-01-01","amount":400001.0}]',
    '[]', '{}', 'not json',
])
def test_childcare_invalid_child_stops(tmp_path, inputs, child_data):
    inputs[1][-1]["보육자녀내역"] = child_data
    with pytest.raises(CalculationError, match="보육자녀내역"):
        run(tmp_path, inputs)


def test_decision_base_and_insurance_month_independent_of_payment(tmp_path, inputs):
    inputs = one_employee(inputs)
    inputs[0][0].update({"보험월": "2026-06", "국민연금 적용월": "2026-01", "국민연금 기준액": "6800999",
                          "건강보험 기준액": "2000000"})
    result = run(tmp_path, inputs)
    assert result.ledger[0]["국민연금"] == 302570
    assert result.ledger[0]["국민연금 기준액"] == 6370000
    assert result.ledger[0]["건강보험 기준액"] == 2000000
    assert result.ledger[0]["장기요양"] == 9440
    assert result.audit["employees"][0]["insurance"]["장기요양"]["before"] == 9448


def test_notice_zero_priority_and_provenance(tmp_path, inputs):
    inputs = one_employee(inputs)
    for kind in ("국민연금", "건강보험", "장기요양", "고용보험"):
        inputs[0][0][kind + " 고지액"] = "0"
    result = run(tmp_path, inputs)
    for kind in ("국민연금", "건강보험", "장기요양", "고용보험"):
        assert result.ledger[0][kind] == 0
        assert result.ledger[0][kind + " 출처"] == "고지액"
    # 고지액이 있어도 비교 계산액의 절사 안내는 붙는다. 미확인 표시는 붙지 않는다.
    assert result.status == DRAFT and result.notes == [EMPLOYMENT_NOTE]


def test_future_departure_is_accepted(tmp_path, inputs):
    inputs[0][0]["퇴사일"] = "2027-02-01"
    assert len(run(tmp_path, inputs).ledger) == 5


def test_rounding_one_place_and_still_unverified(tmp_path, inputs):
    result = run(tmp_path, inputs, rounding=ProvisionalRounding(1, 1, 1))
    assert result.ledger[2]["고용보험"] == 31671
    assert result.ledger[0]["건강보험"] == 125825
    assert result.status == WARNING
    assert result.audit["rounding_policy"]["employment_unit"] == 1
    assert "U5" in result.ledger[0]["미확인 규칙"]


def test_verified_health_and_care_do_not_carry_u5(tmp_path, inputs):
    result = run(tmp_path, inputs)
    assert "U5" not in ";".join(result.unverified)
    assert "U7" not in ";".join(result.unverified)
    assert result.notes == [EMPLOYMENT_NOTE]
    for entry in result.audit["employees"]:
        for kind in ("건강보험", "장기요양"):
            assert entry["insurance"][kind]["unverified"] == ""


def test_health_only_payroll_has_no_insurance_unknown(tmp_path, inputs):
    inputs = one_employee(inputs)
    inputs[0][0].update({"고용보험 피보험": "N", "실업급여 부과 대상": "N"})
    result = run(tmp_path, inputs)
    assert result.unverified == []
    assert result.status == "초안·사람 확정 전"


@pytest.mark.parametrize("policy,health_unknown", [
    (ProvisionalRounding(1, 10, 10), "U5"),
    (ProvisionalRounding(10, 1, 10), ""),
])
def test_custom_health_or_care_rounding_remains_unverified(tmp_path, inputs, policy, health_unknown):
    result = run(tmp_path, inputs, rounding=policy)
    ins = result.audit["employees"][0]["insurance"]
    assert ins["건강보험"]["unverified"] == health_unknown
    assert ins["장기요양"]["unverified"] == "U5"
    assert result.status == WARNING


def test_early_form_is_unverified_even_without_insurance(tmp_path, inputs):
    inputs = ([inputs[0][-1]], [p for p in inputs[1] if p["사번"] == "S005"])
    inputs[0][0].update({"지급일": "2026-02-28", "보험월": "2026-02"})
    for p in inputs[1]:
        p["귀속월"] = "2026-02"
        if p["적용기간"]:
            p["적용기간"] = "2026-02"
    result = run(tmp_path, inputs, "2026-02")
    assert result.unverified == ["U14 과거 월 서식 적용 미확인"]


@pytest.mark.parametrize("suffix", [".xlsx", ".xls"])
def test_excel_first_sheet_equals_csv(tmp_path, inputs, suffix):
    expected = run(tmp_path, inputs)
    paths = []
    for index, data in enumerate(inputs):
        path = tmp_path / f"input{index}{suffix}"
        headers = list(data[0])
        rows = [headers] + [[r[h] for h in headers] for r in data]
        if suffix == ".xlsx":
            book = Workbook()
            for row in rows:
                book.active.append(row)
            book.create_sheet("ignored").append(["not an input"])
            book.save(path)
            book.close()
        else:
            import xlwt
            book = xlwt.Workbook()
            sheet = book.add_sheet("input")
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    sheet.write(i, j, value)
            book.add_sheet("ignored").write(0, 0, "not an input")
            book.save(str(path))
        paths.append(path)
    actual = calculate_payroll(*paths, "2026-11")
    assert actual.ledger == expected.ledger
    assert actual.a01 == expected.a01


def test_csv_bom_and_no_bom_preserve_sources(tmp_path, inputs):
    run(tmp_path, inputs)
    roster, payments = tmp_path / "employees.csv", tmp_path / "payments.csv"
    write_csv(roster, inputs[0], "utf-8")
    before = {p: p.read_bytes() for p in (roster, payments)}
    result = calculate_payroll(roster, payments, "2026-11")
    for item in result.audit["sources"]:
        path = Path(item["file"])
        assert path.read_bytes() == before[path]
        assert item["sha256"] == hashlib.sha256(before[path]).hexdigest()


def test_output_tables_reconcile_and_trace_exactly(tmp_path, inputs):
    result = run(tmp_path, inputs)
    target = export_payroll(result, tmp_path / "out", workplace_name="주식회사 가상검증")
    files = list(target.iterdir())
    assert len(files) == 16  # 11 data files + five individual statements
    assert all(DRAFT in f.name for f in files)
    book = load_workbook(next(target.glob("*.xlsx")), data_only=True)
    try:
        assert book.sheetnames == ["급여대장", "A01", "지방세참고", "정규화", "계산근거", "지급항목", "명세서목록", "변경이력"]
        for sheet in book:
            assert DRAFT in sheet.cell(1, 1).value
            csv_rows = read_csv(next(target.glob(f"*_{sheet.title}.csv")))
            headers = [cell.value for cell in sheet[2]]
            for excel, csv_row in zip(sheet.iter_rows(min_row=3, values_only=True), csv_rows, strict=True):
                assert ["" if v is None else str(v) for v in excel] == [csv_row[h] for h in headers]
        ledger = book["급여대장"]
        headers = [c.value for c in ledger[2]]
        for key, amount in result.totals.items():
            assert ledger.cell(8, headers.index(key) + 1).value == amount
    finally:
        book.close()
    audit = json.loads(next(target.glob("*.json")).read_text(encoding="utf-8"))
    assert audit["status"] == DRAFT and audit["notes"] == [EMPLOYMENT_NOTE]
    assert audit["employees"][2]["insurance"]["건강보험"]["before"] == {"numerator": 2530161, "denominator": 20}
    tax_trace = next(r for r in audit["amount_traces"] if r["사번"] == "S003" and r["항목"] == "소득세")
    assert json.loads(tax_trace["계산 단계"])["income_tax"] == 4210
    source = audit["normalized_payments"][1]["source"]
    assert source["row"] == 3 and source["cells"]["금액"] == "E3"
    assert audit["normalized_payments"][1]["allocations"][0]["exempt"] == 200000


def test_output_failure_is_atomic_and_recoverable(tmp_path, inputs, monkeypatch):
    import openhago.payroll_output as output
    result = run(tmp_path, inputs)
    root = tmp_path / "out"
    real_writer = output.write_workbook
    def fail(*args):
        raise OSError("simulated disk failure after CSV writes")
    monkeypatch.setattr(output, "write_workbook", fail)
    with pytest.raises(OSError, match="disk failure"):
        export_payroll(result, root)
    assert list(root.iterdir()) == []
    monkeypatch.setattr(output, "write_workbook", real_writer)
    target = export_payroll(result, root)
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    second = export_payroll(result, root)
    assert second != target
    assert before == {p.name: p.read_bytes() for p in target.iterdir()}


def test_cli_validation_failure_leaves_no_output(tmp_path, inputs):
    inputs[1][-1]["금액"] = "bad"
    write_csv(tmp_path / "employees.csv", inputs[0])
    write_csv(tmp_path / "payments.csv", inputs[1])
    command = [sys.executable, "-m", "openhago", "--employees", str(tmp_path / "employees.csv"),
               "--payments", str(tmp_path / "payments.csv"), "--month", "2026-11", "--output", str(tmp_path / "out")]
    process = subprocess.run(command, cwd=ROOT, capture_output=True)
    assert process.returncode == 2
    assert not (tmp_path / "out").exists()


def test_duplicate_employee_unknown_header_and_missing_payments(tmp_path, inputs):
    employees, payments = deepcopy(inputs)
    employees[1]["사번"] = employees[0]["사번"]
    with pytest.raises(CalculationError, match="중복"):
        run(tmp_path, (employees, payments))
    employees, payments = deepcopy(inputs)
    for employee in employees:
        employee["임의 감면"] = "0"
    with pytest.raises(CalculationError, match="머리글"):
        run(tmp_path, (employees, payments))
    employees, payments = deepcopy(inputs)
    with pytest.raises(CalculationError, match="양수 지급 내역 없음"):
        run(tmp_path, (employees, payments[:2]))


@pytest.mark.parametrize("field,value", [
    ("신청 제출일", "2026-12-01"), ("적용 시작일", "2026-12-01"),
    ("적용 시작일", "2025-12-01"),
])
def test_ratio_application_dates_stop(tmp_path, inputs, field, value):
    inputs[0][1][field] = value
    with pytest.raises(CalculationError, match="적용 시작일"):
        run(tmp_path, inputs)


def test_prior_year_decision_month_is_valid(tmp_path, inputs):
    inputs[0][0]["국민연금 적용월"] = "2025-07"
    assert run(tmp_path, inputs).ledger[0]["국민연금"] == 166250


@pytest.mark.parametrize("code", ["P03", "P04", "P05"])
def test_overtime_requires_and_preserves_calculation_inputs(tmp_path, inputs, code):
    inputs = one_employee(inputs)
    extra = {**inputs[1][0], "지급항목코드": code, "금액": "15000", "계산유형": "시간",
             "근로시간": "1.5", "단가": "10000", "계산식": "1.5 * 10000"}
    inputs[1].append(extra)
    result = run(tmp_path, inputs)
    assert result.normalized[-1]["input"]["근로시간"] == "1.5"
    assert result.ledger[0]["조회 월급여액"] == 3515000
    extra["근로시간"] = ""
    incomplete = run(tmp_path, inputs)
    assert incomplete.ledger == result.ledger
    target = export_payroll(incomplete, tmp_path / "out")
    listing = read_csv(next(target.glob("*_명세서목록.csv")))
    assert listing[0]["생성 상태"] == "미생성"
    assert "근로시간 누락" in listing[0]["누락 이유"]
    assert not list(target.glob("*.pdf"))


def test_doc_5_car_a01_example(tmp_path, inputs):
    employees = [inputs[0][3]]
    payments = [p for p in inputs[1] if p["사번"] == "S004" and p["지급항목코드"] != "D01"]
    payments[-1]["금액"] = "200000"
    result = run(tmp_path, (employees, payments))
    assert (result.ledger[0]["지급액 계"], result.ledger[0]["조회 월급여액"], result.a01["⑤ 총지급액"]) == (
        3400000, 3000000, 3200000)


def test_xlsx_numeric_dates_and_money_and_formula_rejection(tmp_path, inputs):
    from datetime import datetime
    inputs = one_employee(inputs)
    expected = run(tmp_path, inputs)
    path = tmp_path / "employees.xlsx"
    headers = list(inputs[0][0])
    book = Workbook()
    sheet = book.active
    sheet.append(headers)
    sheet.append([inputs[0][0][h] for h in headers])
    sheet.cell(2, headers.index("지급일") + 1, datetime(2026, 11, 30))
    sheet.cell(2, headers.index("국민연금 기준액") + 1, 3500000)
    book.save(path)
    actual = calculate_payroll(path, tmp_path / "payments.csv", "2026-11")
    assert actual.ledger == expected.ledger
    sheet.cell(2, headers.index("국민연금 기준액") + 1, "=3500000")
    book.save(path)
    book.close()
    with pytest.raises(CalculationError, match="수식/오류"):
        calculate_payroll(path, tmp_path / "payments.csv", "2026-11")


def test_csv_multiline_row_and_malformed_input(tmp_path, inputs):
    inputs = one_employee(inputs)
    inputs[1][0]["항목명"] = "기본급\n월급"
    inputs[1][1]["금액"] = "invalid"
    with pytest.raises(CalculationError, match="4행 금액"):
        run(tmp_path, inputs)
    (tmp_path / "payments.csv").write_text('"unterminated', encoding="utf-8")
    with pytest.raises(CalculationError, match="1행.*CSV"):
        calculate_payroll(tmp_path / "employees.csv", tmp_path / "payments.csv", "2026-11")


def test_xlsx_missing_first_cell_has_file_row_field(tmp_path, inputs):
    run(tmp_path, inputs)
    book = Workbook()
    headers = list(inputs[0][0])
    book.active.append(headers)
    book.active.append([None] + [inputs[0][0][h] for h in headers[1:]])
    path = tmp_path / "missing-id.xlsx"
    book.save(path)
    book.close()
    with pytest.raises(CalculationError, match="missing-id.xlsx.*2행 사번"):
        calculate_payroll(path, tmp_path / "payments.csv", "2026-11")


def test_unsupported_year_stops_and_low_wage_uses_official_guidance(tmp_path, inputs):
    with pytest.raises(CalculationError, match="귀속월"):
        run(tmp_path, inputs, "2027-01")
    inputs = one_employee(inputs)
    inputs[1][0]["금액"] = "769999"
    result = run(tmp_path, inputs)
    assert result.ledger[0]["소득세"] == result.ledger[0]["지방소득세"] == 0
    assert "홈택스 저급여 안내" in result.ledger[0]["소득세 처리"]


def test_d01_sign_and_no_wage_effect(tmp_path, inputs):
    d = next(p for p in inputs[1] if p["지급항목코드"] == "D01")
    d["금액"] = "1"
    with pytest.raises(CalculationError, match="D01은 0 이하"):
        run(tmp_path, inputs)


def test_float_free_audit_and_reproducibility(tmp_path, inputs):
    from openhago.payroll import serializable
    first = run(tmp_path, inputs)
    second = run(tmp_path, inputs)
    assert first == second
    def check(value):
        assert not isinstance(value, float)
        if isinstance(value, dict):
            for child in value.values():
                check(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                check(child)
    check(serializable(first.audit))


# 월 중 입사: 가상 사원, 입력 금액 그대로 계산(일할 없음). 귀속 2026-11.
def _hire_run(tmp_path, inputs, joined, **extra):
    inputs = one_employee(inputs)
    inputs[0][0]["입사일"] = joined
    inputs[0][0].update(extra)
    return run(tmp_path, inputs)


@pytest.mark.parametrize("joined", ["2026-11-02", "2026-11-15", "2026-11-30"])
def test_mid_month_hire_uses_input_amounts_without_proration(tmp_path, inputs, joined):
    base = _hire_run(tmp_path, inputs, "2025-01-01")
    result = _hire_run(tmp_path, inputs, joined)
    mid, ref = result.ledger[0], base.ledger[0]
    assert mid["재직 비고"] == MID_MONTH_HIRE_NOTE and "일할 계산 안 함" in mid["재직 비고"]
    assert ref["재직 비고"] == ""
    # 금액·세액·보험 전부 입력 그대로: 입사일 외에는 기존 재직자와 동일.
    assert {k: v for k, v in mid.items() if k != "재직 비고"} == {k: v for k, v in ref.items() if k != "재직 비고"}
    assert mid["지급액 계"] == sum(int(p["금액"]) for p in inputs[1][:2] if p["지급항목코드"] != "D01")
    assert result.audit["employees"][0]["mid_month_hire"] is True


def test_first_day_hire_is_not_mid_month(tmp_path, inputs):
    result = _hire_run(tmp_path, inputs, "2026-11-01")
    assert result.ledger[0]["재직 비고"] == ""
    assert result.audit["employees"][0]["mid_month_hire"] is False


def test_mid_month_hire_keeps_insurance_input_as_is(tmp_path, inputs):
    # 입사월 보험 공제 자동 조정 없음: 가입 Y + 고지액 입력을 그대로 따른다.
    result = _hire_run(tmp_path, inputs, "2026-11-02", **{"국민연금 고지액": "12340", "건강보험 고지액": "0"})
    assert result.ledger[0]["국민연금"] == 12340
    assert result.ledger[0]["건강보험"] == 0
    assert result.ledger[0]["국민연금 출처"] == "고지액"


def test_hire_after_month_end_stops(tmp_path, inputs):
    with pytest.raises(CalculationError, match="입사일.*말일 이후"):
        _hire_run(tmp_path, inputs, "2026-12-01")


@pytest.mark.parametrize("departed", ["2026-11-20", "2026-11-30"])
def test_mid_month_hire_overlapping_departure_still_stops(tmp_path, inputs, departed):
    with pytest.raises(CalculationError, match="퇴사일.*퇴사월"):
        _hire_run(tmp_path, inputs, "2026-11-02", 퇴사일=departed)


def test_mid_month_hire_with_future_departure_and_export_note(tmp_path, inputs):
    result = _hire_run(tmp_path, inputs, "2026-11-02", 퇴사일="2027-02-01")
    target = export_payroll(result, tmp_path / "out", workplace_name="주식회사 가상검증")
    notice = next(target.glob("*_안내.txt")).read_text(encoding="utf-8")
    assert MID_MONTH_HIRE_NOTE in notice
    ledger = next(target.glob("*_급여대장.csv")).read_text(encoding="utf-8-sig")
    assert MID_MONTH_HIRE_NOTE in ledger
