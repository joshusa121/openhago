"""Independent implementation-2 review: no implementation fixtures or calculators.

Expected taxes are transcribed from docs/01 R1, 9.2/9.3 and the two source
PDFs page 4 (1060~1065: 1040, 1075~1080: 1250, family 1).
Insurance arithmetic is independent; U7 withholding rounding remains provisional.
"""
import csv
from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys

import pytest
from openpyxl import Workbook, load_workbook

from openhago.payroll import calculate_payroll, WARNING, DRAFT, EMPLOYMENT_NOTE
from openhago.payroll_output import export_payroll
from openhago.withholding import CalculationError


MONTHS = ("2026-02", "2026-03", "2026-06", "2026-07", "2026-10", "2026-11")
FIXTURES = Path(__file__).parent / "fixtures" / "payroll_independent"


def independent_inputs(month):
    employees, payments = [], []
    # eid, gross taxable W, family, tax children, ratio, pension, health
    people = [
        ("I01", 3000000, 1, 0, 100, 5123999, 4123456),
        ("I02", 5000000, 3, 0, 80, 8000999, 200000000),
        ("I03", 3000000, 1, 0, 100, 0, 1),
        ("I04", 10000001, 2, 0, 120, 1678999, 2143567),
        ("I05", 1061234, 1, 0, 80, 999999, 2345678),
        ("I06", 1075432, 1, 0, 80, 6543999, 2789123),
        ("I07", 3502345, 4, 2, 120, None, None),
        ("I08", 10000000, 1, 0, 100, 6400999, 3000001),
    ]
    for eid, wage, family, children, ratio, pension, health in people:
        active = pension is not None
        e = {"사번": eid, "성명": "검증" + eid, "입사일": "2024-04-01",
             "고용형태": "상용", "거주자 여부": "Y", "주/종 근무지": "주",
             "공제대상가족수": family, "공제대상자녀수": children,
             "원천징수비율": ratio, "신청 제출일": "2026-01-02" if ratio != 100 else "",
             "적용 시작일": "2026-01-03" if ratio != 100 else "", "지급일": month + "-20",
             "보험월": month, "국민연금 가입": "Y" if active else "N",
             "국민연금 납부예외": "N", "건강보험 자격": "Y" if active else "N",
             "장기요양 가입 제외": "N", "장기요양 경감": "N",
             "고용보험 피보험": "Y" if active else "N", "실업급여 부과 대상": "Y" if active else "N",
             "예외사항": "없음", "국민연금 기준액": pension if active else "",
             "국민연금 적용월": "2025-12" if active else "",
             "건강보험 기준액": health if active else "", "건강보험 적용월": "2025-12" if active else ""}
        if eid == "I04":
            e.update({"국민연금 고지액": 77777, "건강보험 고지액": 81234,
                      "장기요양 고지액": 10000, "고용보험 고지액": 0})
        employees.append(e)
        def pay(code, amount, **extra):
            p = {"사번": eid, "귀속월": month, "지급항목코드": code, "항목명": "독립" + code,
                 "금액": amount, "과세구분": "공제" if code == "D01" else "과세",
                 "A01 포함": "N" if code == "D01" else "Y", "예외사항": "없음",
                 "현금 지급": "Y", "학자금 여부": "N", "특수비과세 대상": "N", "계산유형": "고정"}
            p.update(extra)
            payments.append(p)
        def exempt(code, amount, kind, **extra):
            fields = {"과세구분": "비과세", "법적 근거": kind, "요건 확인": "Y",
                      "한도 유형": "자녀별월" if kind == "법12③머2)" else "월",
                      "한도 집계 키": kind, "적용기간": month,
                      "국민연금 보수 포함": "N", "건강보험 보수 포함": "N", "고용보험 보수 포함": "N"}
            fields.update(extra)
            pay(code, amount, **fields)
        if eid == "I01":
            pay("P01", 2879999)
            exempt("P07", 180001, "법12③러", **{"식사 제공": "N"})
            exempt("P12", 89999, "법12③러", **{"식사 제공": "N"})
            exempt("P08", 250001, "영12③", **{"A01 포함": "N", "본인 차량": "Y", "직접 운전": "Y",
                   "업무 이용": "Y", "실제 여비 대체": "Y", "사업체 규정": "Y"})
            pay("D01", -54321)
        elif eid == "I02":
            pay("P01", 4949999)
            exempt("P10", 450001, "법12③머2)", **{"보육자녀내역": json.dumps([
                {"id": "K1", "birth_date": "2020-04-02", "amount": 250001},
                {"id": "K2", "birth_date": "2023-09-09", "amount": 200000}])})
        elif eid == "I03":
            pay("P01", 2800001)
            exempt("P07", 199999, "법12③러", **{"요건 확인": "N", "식사 제공": "Y"})
        elif eid == "I04":
            pay("P01", wage)
            exempt("P07", 199999, "법12③러", **{"식사 제공": "N"})
            pay("D01", -76543)
        else:
            pay("P01", wage)
            if eid in ("I05", "I06"):
                pay("D01", -11111 if eid == "I05" else 0)
    return employees, payments


def write_input(path, rows, encoding="utf-8-sig"):
    headers = list(dict.fromkeys(key for row in rows for key in row))
    if path.suffix == ".csv":
        with path.open("w", encoding=encoding, newline="") as f:
            w = csv.DictWriter(f, fieldnames=headers)
            w.writeheader()
            w.writerows(rows)
    elif path.suffix == ".xls":
        import xlwt
        book = xlwt.Workbook()
        sheet = book.add_sheet("독립입력")
        for ri, values in enumerate([headers] + [[r.get(k, "") for k in headers] for r in rows]):
            for ci, value in enumerate(values):
                sheet.write(ri, ci, value)
        book.save(str(path))
    else:
        book = Workbook()
        book.active.title = "독립입력"
        book.active.append(headers)
        for row in rows:
            book.active.append([row.get(k, "") for k in headers])
        book.create_sheet("무시할둘째시트").append(["미지원 머리글"])
        book.save(path)
        book.close()


def run_inputs(tmp_path, month="2026-11", mutate=None, suffix=".csv", encoding="utf-8-sig"):
    employees, payments = independent_inputs(month)
    if mutate:
        mutate(employees, payments)
    ep, pp = tmp_path / ("employees" + suffix), tmp_path / ("payments" + suffix)
    write_input(ep, employees, encoding)
    write_input(pp, payments, encoding)
    return calculate_payroll(ep, pp, month)


def expected(month):
    # Independent transcription of each whole employee, never production calculators.
    inputs = [
        ("I01", 3400000, 3000000, 400000, 3200000, F(74350), 0, 100, 5123999, 4123456, 54321),
        ("I02", 5400000, 5000000, 400000, 5400000, F(237850), 0, 80, 8000999, 200000000, 0),
        ("I03", 3000000, 3000000, 0, 3000000, F(74350), 0, 100, 0, 1, 0),
        ("I04", 10200000, 10000001, 199999, 10200000, F(1431570 + 25000) + F(343, 1000), 0, 120, 1678999, 2143567, 76543),
        ("I05", 1061234, 1061234, 0, 1061234, F(1040), 0, 80, 999999, 2345678, 11111),
        ("I06", 1075432, 1075432, 0, 1075432, F(1250), 0, 80, 6543999, 2789123, 0),
        ("I07", 3502345, 3502345, 0, 3502345, F(49340), 2, 120, None, None, 0),
        ("I08", 10000000, 10000000, 0, 10000000, F(1507400), 0, 100, 6400999, 3000001, 0),
    ]
    def truncate(value):
        return int(value // 10) * 10
    result = {}
    for eid, gross, wage, exempt, a01, table, children, ratio, np_base, hi_base, other in inputs:
        child_cut = (29160 if month < "2026-03" else 45830) if children else 0
        income = truncate(max(0, table - child_cut) * F(ratio, 100))
        income = income if income >= 1000 else 0
        local = truncate(F(income, 10))
        if np_base is None:
            np = hi = care = ei = pension_base = 0
            health_raw = care_raw = ei_raw = F(0)
        else:
            lo, high = (400000, 6370000) if month < "2026-07" else (410000, 6590000)
            pension_base = max(lo, min(high, np_base // 1000 * 1000))
            np = truncate(F(pension_base * 475, 10000))
            health_raw = max(F(20160), min(F(9183480), F(hi_base * 719, 10000))) / 2
            hi = truncate(health_raw)
            if eid == "I04":
                np, hi = 77777, 81234
            care_raw = hi * (F(9448, 71900) if month < "2026-11" else F(1314, 10000))
            care = truncate(care_raw)
            ei_raw = F(wage * 9, 1000)
            ei = truncate(ei_raw)
            if eid == "I04":
                care, ei = 10000, 0
        deductions = income + local + np + hi + care + ei + other
        result[eid] = {"지급액 계": gross, "과세 지급액": wage, "비과세 지급액": exempt,
            "조회 월급여액": wage, "A01 포함 지급액": a01, "소득세": income, "지방소득세": local,
            "국민연금": np, "건강보험": hi, "장기요양": care, "고용보험": ei,
            "국민연금 기준액": pension_base, "건강보험 기준액": hi_base or 0,
            "장기요양 기준액": hi, "고용보험 기준액": wage if np_base is not None else 0,
            "기타공제액": other, "공제 계": deductions, "차인지급액": gross - deductions,
            "health_raw": health_raw, "care_raw": care_raw, "ei_raw": ei_raw}
        # Notice offsets independently hand checked: 77777-79700, 81234-77060,
        # 10000-10670 (both care periods), 0-90000. Others have no overrides.
        for kind, adjustment in [("국민연금", -1923), ("건강보험", 4174), ("장기요양", -670), ("고용보험", -90000)]:
            result[eid][kind + " 조정액"] = adjustment if eid == "I04" else 0
    return result


@pytest.mark.parametrize("month", MONTHS)
@pytest.mark.parametrize("suffix,encoding", [(".csv", "utf-8-sig"), (".csv", "utf-8"), (".xlsx", "utf-8"), (".xls", "utf-8")])
def test_independent_employee_amounts_and_exports(tmp_path, month, suffix, encoding):
    result = run_inputs(tmp_path, month, suffix=suffix, encoding=encoding)
    oracle = expected(month)
    # U7(고용 10원 절사)는 안내만 붙인다. 2026-06 이전 달의 서식 미확인(U14)만 미확인 표시를 남긴다.
    expected_status = WARNING if month < "2026-06" else DRAFT
    assert result.status == expected_status
    assert EMPLOYMENT_NOTE in result.notes
    for record, evidence in zip(result.ledger, result.audit["employees"]):
        target = oracle[record["사번"]]
        for field, value in target.items():
            if not field.endswith("_raw"):
                assert record[field] == value, (month, record["사번"], field)
        for kind, field in [("건강보험", "health_raw"), ("장기요양", "care_raw"), ("고용보험", "ei_raw")]:
            assert evidence["insurance"][kind]["before"] == target[field]
        if record["사번"] != "I07":
            assert record["검증 상태"] == expected_status
            assert "U5" not in record["미확인 규칙"] and "U7" not in record["미확인 규칙"]
            assert record["참고 안내"] == EMPLOYMENT_NOTE
        for item in [x for x in result.normalized if x["employee"] == record["사번"]]:
            assert record[item["code"]] == item["amount"]
            assert item["source"]["row"] >= 2 and "금액" in item["source"]["cells"]
    for field, total in result.totals.items():
        assert total == sum(row[field] for row in result.ledger)
    assert result.a01["④ 인원"] == 8
    assert result.a01["⑤ 총지급액"] == sum(r["A01 포함 지급액"] for r in oracle.values())
    assert result.a01["⑥ 소득세 등"] == sum(r["소득세"] for r in oracle.values())
    folder = export_payroll(result, tmp_path / "out")
    book = load_workbook(next(folder.glob("*.xlsx")), data_only=True)
    try:
        for sheet in book:
            assert expected_status in sheet.cell(1, 1).value
            source = next(folder.glob("*_" + sheet.title + ".csv"))
            assert source.read_bytes().startswith(b"\xef\xbb\xbf")
            with source.open(encoding="utf-8-sig", newline="") as f:
                csv_rows = list(csv.reader(f))
            excel_rows = [["" if v is None else str(v) for v in row]
                          for row in sheet.iter_rows(min_row=2, values_only=True)]
            assert excel_rows == csv_rows, sheet.title
    finally:
        book.close()
    # No output can recursively contain float money intermediates.
    def exact(value):
        assert not isinstance(value, float)
        if isinstance(value, dict):
            for v in value.values():
                exact(v)
        if isinstance(value, (list, tuple)):
            for v in value:
                exact(v)
    exact(result.audit)


@pytest.mark.parametrize("field,value", [
    ("사번", "UNKNOWN"), ("귀속월", "2026-10"), ("금액", "1,000"),
    ("금액", "1000.0"), ("금액", "₩1000"), ("금액", ""), ("금액", "-1"),
    ("지급항목코드", "P06"), ("지급항목코드", "P09"), ("지급항목코드", "P11"),
    ("학자금 여부", "Y"), ("특수비과세 대상", "Y"), ("현금 지급", "N"),
    ("예외사항", "정산"), ("표 조회 제외액", "1"),
])
def test_payment_stop_no_partial_output(tmp_path, field, value):
    e, p = independent_inputs("2026-11")
    p[0][field] = value
    assert_cli_stops(tmp_path, e, p, "payments.csv", "2행", field)


def assert_cli_stops(tmp_path, employees, payments, filename, row, reason):
    ep, pp, out = tmp_path / "employees.csv", tmp_path / "payments.csv", tmp_path / "out"
    write_input(ep, employees)
    write_input(pp, payments)
    proc = subprocess.run([sys.executable, "-m", "openhago", "--employees", str(ep), "--payments", str(pp),
                           "--month", "2026-11", "--output", str(out)], capture_output=True, encoding="utf-8",
                          env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 2, proc.stderr
    assert filename in proc.stderr and row in proc.stderr and reason in proc.stderr, proc.stderr
    assert "Traceback" not in proc.stderr
    assert not out.exists() or not list(out.iterdir())


@pytest.mark.parametrize("field,value", [
    ("입사일", "2026-12-01"), ("퇴사일", "2026-11-15"), ("지급일", "2026-12-01"),
    ("고용형태", "일용"), ("거주자 여부", "N"), ("주/종 근무지", "종"),
    ("국민연금 기준액", ""), ("국민연금 적용월", ""), ("건강보험 기준액", ""), ("건강보험 적용월", ""),
    ("공제대상가족수", "0"), ("공제대상자녀수", "2"), ("예외사항", "세액감면"),
    ("예외사항", "휴직"), ("예외사항", "지원"), ("예외사항", "소급 변경"),
    ("국민연금 납부예외", "Y"), ("장기요양 가입 제외", "Y"), ("장기요양 경감", "Y"),
    ("실업급여 부과 대상", "N"), ("보험월", "2027-01"), ("국민연금 적용월", "2026-12"),
])
def test_employee_stop_no_partial_output(tmp_path, field, value):
    e, p = independent_inputs("2026-11")
    e[0][field] = value
    assert_cli_stops(tmp_path, e, p, "employees.csv", "2행", field)


@pytest.mark.parametrize("field", ["법적 근거", "요건 확인", "한도 유형", "한도 집계 키", "적용기간", "식사 제공",
                                    "국민연금 보수 포함", "건강보험 보수 포함", "고용보험 보수 포함"])
def test_missing_exemption_evidence(tmp_path, field):
    e, p = independent_inputs("2026-11")
    p[1][field] = ""
    assert_cli_stops(tmp_path, e, p, "payments.csv", "3행", field)


def test_duplicate_code(tmp_path):
    e, p = independent_inputs("2026-11")
    p.insert(1, deepcopy(p[0]))
    assert_cli_stops(tmp_path, e, p, "payments.csv", "3행", "중복")


def test_failed_export_cleans_staging_and_preserves_previous_run(tmp_path, monkeypatch):
    import openhago.payroll_output as output
    result = run_inputs(tmp_path)
    root = tmp_path / "out"
    root.mkdir()
    keep = root / "previous.txt"
    keep.write_text("previous run", encoding="utf-8")
    def fail(*args):
        raise OSError("injected disk write failure")
    monkeypatch.setattr(output, "write_workbook", fail)
    with pytest.raises(OSError):
        export_payroll(result, root)
    assert list(root.iterdir()) == [keep]
    assert keep.read_text() == "previous run"


@pytest.mark.parametrize("field", ["국민연금 고지액", "건강보험 고지액", "장기요양 고지액", "고용보험 고지액"])
def test_zero_notice_is_not_blank(tmp_path, field):
    a = run_inputs(tmp_path, mutate=lambda e, p: e[0].update({field: ""}))
    b = run_inputs(tmp_path, mutate=lambda e, p: e[0].update({field: 0}))
    kind = field.removesuffix(" 고지액")
    assert a.ledger[0][kind] > 0
    assert b.ledger[0][kind] == 0 and b.ledger[0][kind + " 출처"] == "고지액"
    assert b.status == DRAFT and EMPLOYMENT_NOTE in b.notes  # 고지액이 있어도 안내는 남는다


def test_separate_insurance_month_and_future_departure(tmp_path):
    r = run_inputs(tmp_path, mutate=lambda e, p: e[1].update({"보험월": "2026-06", "퇴사일": "2027-02-01"}))
    assert r.ledger[1]["국민연금"] == 302570
    assert r.audit["employees"][1]["insurance"]["장기요양"]["rate"] == F(9448, 71900)


def test_overlong_integer_reports_source(tmp_path):
    e, p = independent_inputs("2026-11")
    p[0]["금액"] = "9" * 5000
    assert_cli_stops(tmp_path, e, p, "payments.csv", "2행", "금액")


@pytest.mark.parametrize("damage", ["zip", "missing_xml", "invalid_xml"])
def test_corrupt_xlsx_reports_input_filename(tmp_path, damage):
    from zipfile import ZipFile
    bad = tmp_path / "corrupt.xlsx"
    if damage == "zip":
        bad.write_bytes(b"not a ZIP workbook")
    else:
        with ZipFile(bad, "w") as archive:
            if damage == "invalid_xml":
                archive.writestr("[Content_Types].xml", "<invalid")
            else:
                archive.writestr("unrelated.txt", "no workbook")
    e, p = independent_inputs("2026-11")
    pp = tmp_path / "payments.csv"
    write_input(pp, p)
    with pytest.raises(CalculationError, match="corrupt.xlsx"):
        calculate_payroll(bad, pp, "2026-11")


def test_control_character_reports_source(tmp_path):
    e, p = independent_inputs("2026-11")
    e[0]["성명"] = "invalid\x01name"
    assert_cli_stops(tmp_path, e, p, "employees.csv", "2행", "성명")


def test_hundred_employee_export_has_full_external_evidence(tmp_path):
    # Aggregate trace must not make ordinary workplace sizes unexportable.
    def expand(e, p):
        prototype, lines = deepcopy(e[0]), deepcopy(p[:5])
        for n in range(92):
            eid = f"X{n:02}"
            e.append({**prototype, "사번": eid})
            p.extend({**line, "사번": eid} for line in lines)
    result = run_inputs(tmp_path, mutate=expand)
    assert result.a01["④ 인원"] == 100
    folder = export_payroll(result, tmp_path / "out")
    evidence = json.loads(next(folder.glob("*.json")).read_text(encoding="utf-8"))
    assert len(evidence["employees"]) == 100
    assert evidence["totals"] == result.totals
    for row in evidence["amount_traces"]:
        if row["사번"] == "합계":
            refs = json.loads(row["원자료 셀"])
            ref = refs[0]
            contributors = [r for r in evidence["amount_traces"]
                            if r["사번"] != "합계" and r["항목"] == ref["항목"]]
            assert len(contributors) == ref["사원 수"] == 100
            expected_total = len(contributors) if row["항목"] == "A01: ④ 인원" else sum(r["금액"] for r in contributors)
            assert row["금액"] == expected_total
            assert all(json.loads(r["원자료 셀"]) or r["금액"] == 0 for r in contributors)


def test_child_ineligible_does_not_get_allowance(tmp_path):
    def ineligible(e, p):
        child = next(x for x in p if x["지급항목코드"] == "P10")
        child["요건 확인"] = "N"
    result = run_inputs(tmp_path, mutate=ineligible)
    assert result.ledger[1]["비과세 지급액"] == 0
    assert result.ledger[1]["과세 지급액"] == 5400000


@pytest.mark.parametrize("suffix", [".csv", ".xlsx", ".xls"])
@pytest.mark.parametrize("amount", ["1,000", "1000.0", "₩1000", "", 1000.5])
def test_invalid_amounts_across_formats(tmp_path, suffix, amount):
    with pytest.raises(CalculationError, match=r"payments.*(2행|2).*금액"):
        run_inputs(tmp_path, suffix=suffix, mutate=lambda e, p: p[0].update({"금액": amount}))


@pytest.mark.parametrize("month", MONTHS)
def test_saved_independent_input_files(month):
    result = calculate_payroll(FIXTURES / (month + "-employees.csv"),
                               FIXTURES / (month + "-payments.csv"), month)
    for actual in result.ledger:
        for key, value in expected(month)[actual["사번"]].items():
            if not key.endswith("_raw"):
                assert actual[key] == value


if __name__ == "__main__":
    # Reproducible review fixtures, intentionally separate from implementer examples.
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for month in MONTHS:
        e, p = independent_inputs(month)
        write_input(FIXTURES / (month + "-employees.csv"), e)
        write_input(FIXTURES / (month + "-payments.csv"), p)
    write_input(FIXTURES / "expected.csv", [
        {"귀속월": month, "사번": eid, "검증 상태": "참고 안내 포함(고용 10원 절사)", **values}
        for month in MONTHS for eid, values in expected(month).items()])
