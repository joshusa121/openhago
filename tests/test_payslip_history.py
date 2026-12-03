"""Q3/Q4/Q5 and six statement fields, verified from emitted PDFs."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from openpyxl import load_workbook
from pypdf import PdfReader
import pytest

from openhago import CalculationError
from openhago.insurance import ProvisionalRounding
from openhago.payroll import DRAFT
from openhago.payroll_output import export_payroll as export_result
from test_payroll import inputs, run, read_csv  # shared fictional input fixture only


def export_payroll(*args, **kwargs):
    return export_result(*args, workplace_name="주식회사 가상검증", **kwargs)


def audit(folder):
    return json.loads(next(folder.glob("*_계산근거.json")).read_text(encoding="utf-8"))


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def variable_inputs(inputs):
    original = inputs[1][0]
    for code, label, quantity, mode in (("P03", "연장근로수당", "2.5", "시간"),
                                        ("P04", "야간근로수당", "1.5", "시간"),
                                        ("P05", "휴일근로수당", "3", "시간"),
                                        ("P02", "일수 직책수당", "20", "일수")):
        inputs[1].append({**original, "지급항목코드": code, "항목명": label, "금액": "15000",
                          "계산유형": mode, "출근일수" if mode == "일수" else "근로시간": quantity,
                          "단가": "10000", "계산식": f"{quantity} * 10000 (입력 증빙)"})
    return inputs


def test_six_required_fields_amounts_and_embedded_korean_font(tmp_path, inputs):
    result = run(tmp_path, variable_inputs(inputs))
    folder = export_payroll(result, tmp_path / "out", workplace="fictional")
    listing = read_csv(next(folder.glob("*_명세서목록.csv")))
    assert len(listing) == len(result.ledger) == 5
    for record, item in zip(result.ledger, listing, strict=True):
        pdf = PdfReader(folder / item["파일"])
        assert len(pdf.pages) == 1
        text = pdf.pages[0].extract_text()
        # Identity, date, gross wage, component amounts, methods, deductions.
        for required in (record["성명"], record["사번"], record["지급일"], "임금 총액", "계산방법",
                         "지급 항목", "공제 항목", "공제 계", "차인지급액", record["규칙 버전"], DRAFT):
            assert required in text
        for field in ("지급액 계", "소득세", "지방소득세", "국민연금", "건강보험", "장기요양",
                      "고용보험", "기타공제액", "공제 계", "차인지급액"):
            assert f"{record[field]:,}" in text
        for payment in result.normalized:
            if payment["employee"] == record["사번"] and payment["code"] != "D01":
                assert f"{payment['amount']:,}" in text
                assert payment["input"]["항목명"] in text
        assert "주민등록번호" not in text
        assert "\ufffd" not in text
        fonts = [f.get_object() for f in pdf.pages[0]["/Resources"]["/Font"].values()]
        assert any("/FontFile2" in f.get("/FontDescriptor", {}) for f in fonts)
    text = PdfReader(folder / listing[0]["파일"]).pages[0].extract_text()
    for expected in ("연장근로시간 2.5 시간", "야간근로시간 1.5 시간", "휴일근로시간 3 시간",
                     "출근일수 20 일", "단가 10,000 원", "2.5 * 10000"):
        assert expected in text
    # Deliberately inconsistent formula: supplied wage stays 15,000, never 25,000.
    assert result.ledger[0]["P03"] == 15000
    assert "25,000" not in text
    assert sum(int(r["차인지급액"]) for r in listing) == result.totals["차인지급액"]
    book = load_workbook(next(folder.glob("*.xlsx")), data_only=True)
    try:
        assert book["명세서목록"].max_row == 7
        names = {row[3] for row in book["지급항목"].iter_rows(min_row=3, values_only=True)}
        assert "연장근로수당" in names
    finally:
        book.close()


@pytest.mark.parametrize("mode,field", [("시간", "근로시간"), ("일수", "출근일수"),
                                      ("시간", "단가"), ("시간", "계산식"), ("일수", "단가"), ("일수", "계산식")])
def test_missing_evidence_excludes_only_one_statement(tmp_path, inputs, mode, field):
    row = inputs[1][0]
    row.update({"계산유형": mode, "근로시간": "1.5", "출근일수": "20", "단가": "10000", "계산식": "입력 산식"})
    row[field] = ""
    result = run(tmp_path, inputs)
    folder = export_payroll(result, tmp_path / "out")
    listing = read_csv(next(folder.glob("*_명세서목록.csv")))
    assert len(list(folder.glob("*.pdf"))) == 4
    assert listing[0]["생성 상태"] == "미생성" and listing[0]["파일"] == ""
    assert field + " 누락" in listing[0]["누락 이유"]
    assert "payments.csv" in listing[0]["누락 이유"] and "2행" in listing[0]["누락 이유"]
    assert all(r["생성 상태"] == "생성·초안" for r in listing[1:])
    assert result.ledger[0]["지급액 계"] == 3700000


def test_long_methods_are_not_truncated_and_warning_repeats(tmp_path, inputs):
    variable_inputs(inputs)
    inputs[1][-1]["계산식"] = "긴 계산방법 <확인> & 입력 " * 350 + "마지막증빙"
    result = run(tmp_path, inputs)
    folder = export_payroll(result, tmp_path / "out")
    pdf = PdfReader(next(folder.glob("*S001*.pdf")))
    assert len(pdf.pages) > 1
    texts = [page.extract_text() for page in pdf.pages]
    assert all(DRAFT in text and "S001" in text for text in texts)
    assert "마지막증빙" in "".join(texts)


def test_missing_glyph_is_reported_instead_of_broken_pdf(tmp_path, inputs):
    inputs[0][0]["성명"] = "가상 😀"
    folder = export_payroll(run(tmp_path, inputs), tmp_path / "out")
    listing = read_csv(next(folder.glob("*_명세서목록.csv")))
    assert "U+1F600" in listing[0]["누락 이유"]
    assert not list(folder.glob("*S001*.pdf"))


def test_case_distinct_employee_ids_have_distinct_files(tmp_path, inputs):
    inputs[0][1]["사번"] = "s001"
    for payment in inputs[1]:
        if payment["사번"] == "S002":
            payment["사번"] = "s001"
    folder = export_payroll(run(tmp_path, inputs), tmp_path / "out")
    listing = read_csv(next(folder.glob("*_명세서목록.csv")))
    assert len({r["파일"].lower() for r in listing}) == 5
    assert len(list(folder.glob("*.pdf"))) == 5
    assert "S001" in PdfReader(folder / listing[0]["파일"]).pages[0].extract_text()
    assert "s001" in PdfReader(folder / listing[1]["파일"]).pages[0].extract_text()


def test_revisions_raw_input_change_and_signed_differences(tmp_path, inputs):
    root = tmp_path / "out"
    first = export_payroll(run(tmp_path, inputs), root, workplace="office-a")
    saved = snapshot(first)
    inputs[1][0]["금액"] = "3400000"
    second = export_payroll(run(tmp_path, inputs), root, workplace="office-a")
    history = audit(second)["history"]
    assert history["revision"] == 2 and history["previous"] == first.name
    assert history["input_changed"] and not history["rules_changed"]
    diff = next(r for r in history["differences"] if r["사번"] == "S001" and r["항목"] == "P01")
    assert (diff["이전 금액"], diff["현재 금액"], diff["차이"]) == (3500000, 3400000, -100000)
    assert all(r["사번"] == "S001" for r in history["differences"])
    assert snapshot(first) == saved
    third = export_payroll(run(tmp_path, inputs), root, workplace="office-a")
    history = audit(third)["history"]
    assert not history["input_changed"] and not history["rules_changed"]
    assert history["differences"][0]["항목"] == "금액 차이 없음"
    assert len(list(root.iterdir())) == 3


def test_rule_only_and_combined_changes(tmp_path, inputs):
    root = tmp_path / "out"
    export_payroll(run(tmp_path, inputs), root)
    changed = run(tmp_path, inputs, rounding=ProvisionalRounding(employment_unit=1))
    second = export_payroll(changed, root)
    history = audit(second)["history"]
    assert history["rules_changed"] and not history["input_changed"]
    assert any(r["항목"] == "고용보험" and r["차이"] == 1 for r in history["differences"])
    inputs[1][0]["금액"] = "3400000"
    third = export_payroll(run(tmp_path, inputs), root)
    history = audit(third)["history"]
    assert history["rules_changed"] and history["input_changed"]


def test_version_only_change_with_same_amounts_is_visible(tmp_path, inputs):
    result = run(tmp_path, inputs)
    root = tmp_path / "out"
    export_payroll(result, root)
    changed = deepcopy(result)
    changed.audit["version"] = "fictional-rule-revision"
    second = export_payroll(changed, root)
    row = audit(second)["history"]["differences"][0]
    assert row["규칙 변경"] == "Y" and row["항목"] == "금액 차이 없음"


def test_workplace_and_month_are_separate_histories(tmp_path, inputs):
    root = tmp_path / "out"
    result = run(tmp_path, inputs)
    export_payroll(result, root, workplace="office-a")
    other = export_payroll(result, root, workplace="office-b")
    assert audit(other)["history"]["revision"] == 1
    for employee in inputs[0]:
        employee["지급일"] = "2026-12-30"
    for payment in inputs[1]:
        payment["귀속월"] = "2026-12"
        if payment.get("적용기간"):
            payment["적용기간"] = "2026-12"
    next_month = export_payroll(run(tmp_path, inputs, "2026-12"), root, workplace="office-a")
    assert audit(next_month)["history"]["revision"] == 1


def test_removed_and_added_employees_are_distinguished(tmp_path, inputs):
    root = tmp_path / "out"
    export_payroll(run(tmp_path, inputs), root)
    reduced = (inputs[0][1:], [p for p in inputs[1] if p["사번"] != "S001"])
    second = export_payroll(run(tmp_path, reduced), root)
    removed = audit(second)["history"]["differences"]
    assert any("사원 제외" in r["변경 구분"] and r["현재 금액"] == "" and r["차이"] == -3500000 for r in removed)
    third = export_payroll(run(tmp_path, inputs), root)
    assert any("사원 추가" in r["변경 구분"] and r["차이"] == 3500000 for r in audit(third)["history"]["differences"])


@pytest.mark.parametrize("failure_point", ["pdf", "workbook", "rename"])
def test_failed_revision_has_no_partial_files_and_can_retry(tmp_path, inputs, monkeypatch, failure_point):
    import openhago.payroll_output as output
    import openhago.payslip as payslip
    root = tmp_path / "out"
    result = run(tmp_path, inputs)
    first = export_payroll(result, root)
    before = snapshot(root)
    def fail(*args, **kwargs):
        raise OSError("injected output failure")
    with monkeypatch.context() as patch:
        if failure_point == "pdf":
            original = payslip.write_statement
            def partial(*args, **kwargs):
                original(*args, **kwargs)
                fail()
            patch.setattr(payslip, "write_statement", partial)
        elif failure_point == "workbook":
            patch.setattr(output, "write_workbook", fail)
        else:
            patch.setattr(Path, "rename", fail)
        with pytest.raises(OSError, match="injected"):
            export_payroll(result, root)
    assert snapshot(root) == before and list(root.iterdir()) == [first]
    retry = export_payroll(result, root)
    assert audit(retry)["history"]["revision"] == 2


def test_corrupt_prior_and_concurrent_lock_stop_without_publish(tmp_path, inputs):
    root = tmp_path / "out"
    result = run(tmp_path, inputs)
    first = export_payroll(result, root)
    lock = root / ".default_2026-11.lock"
    lock.write_text("another process", encoding="utf-8")
    with pytest.raises(CalculationError, match="작업 중"):
        export_payroll(result, root)
    assert lock.read_text() == "another process"
    lock.unlink()
    next(first.glob("*.json")).write_text("broken", encoding="utf-8")
    with pytest.raises(CalculationError, match="이전 판"):
        export_payroll(result, root)
    assert list(root.iterdir()) == [first]


@pytest.mark.parametrize("workplace", ["../other", "C:/other", "Office", "", "a" * 41])
def test_invalid_workplace_does_not_create_output(tmp_path, inputs, workplace):
    root = tmp_path / "out"
    with pytest.raises(CalculationError, match="사업장 식별자"):
        export_payroll(run(tmp_path, inputs), root, workplace=workplace)
    assert not root.exists()
