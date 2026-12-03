"""Independent statement reconciliation and publication failure probes."""
from copy import deepcopy
import csv
import hashlib
import json
import multiprocessing
from pathlib import Path
import re

import pdfplumber
from openpyxl import load_workbook
from pypdf import PdfReader
import pytest

from openhago import CalculationError
from openhago.payroll import calculate_payroll, DRAFT
from openhago.payroll_output import export_payroll
from payslip_cases import cases, write_inputs

NAME = "주식회사 가상독립검증"
DEDUCTIONS = ("소득세", "지방소득세", "국민연금", "건강보험", "장기요양", "고용보험", "기타공제액")


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def calculate(tmp_path, values=None):
    return calculate_payroll(*write_inputs(tmp_path, values), "2026-11")


def export(result, root, name=NAME):
    return export_payroll(result, root, workplace="internal-id", workplace_name=name)


def listing(folder):
    return read_csv(next(folder.glob("*_명세서목록.csv")))


def audit(folder):
    return json.loads(next(folder.glob("*_계산근거.json")).read_text(encoding="utf-8"))["history"]


def hashes(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


def pdf_amount(pages, label, side):
    """Bind the value to its label and column, rather than search any matching number."""
    found = []
    for page in pages:
        words = page.extract_words()
        for anchor in words:
            if anchor["text"] != label or (side == "left" and anchor["x0"] > 60) or (
                    side == "right" and not 300 < anchor["x0"] < 400):
                continue
            low, high = (199, 303) if side == "left" else (456, 560)
            if side == "net":
                low, high = 303, 560
            candidates = [w for w in words if abs(w["bottom"] - anchor["bottom"]) < 2
                          and low <= w["x0"] and w["x1"] <= high + .1
                          and re.fullmatch(r"-?\d[\d,]*", w["text"])]
            if len(candidates) == 1:
                found.append(int(candidates[0]["text"].replace(",", "")))
    assert len(found) == 1, (label, side, found)
    return found[0]


def reconcile(folder):
    ledger = {r["사번"]: r for r in read_csv(next(folder.glob("*_급여대장.csv"))) if r["사번"] != "합계"}
    items = read_csv(next(folder.glob("*_지급항목.csv")))
    comparisons = []
    for row in listing(folder):
        record = ledger[row["사번"]]
        assert row["생성 상태"] == "생성·초안" and row["검증 상태"] == DRAFT
        with pdfplumber.open(folder / row["파일"]) as document:
            pages = document.pages
            wages = [p for p in items if p["사번"] == row["사번"] and p["코드"] != "D01"]
            actual = {p["코드"]: pdf_amount(pages, p["코드"], "left") for p in wages}
            actual.update({k: pdf_amount(pages, k, "right") for k in DEDUCTIONS})
            actual["지급액 계"] = pdf_amount(pages, "지급액", "left")
            actual["공제 계"] = pdf_amount(pages, "공제", "right")
            actual["차인지급액"] = pdf_amount(pages, "차인지급액", "net")
            assert sum(actual[p["코드"]] for p in wages) == actual["지급액 계"]
            assert sum(actual[k] for k in DEDUCTIONS) == actual["공제 계"]
            assert actual["지급액 계"] - actual["공제 계"] == actual["차인지급액"]
            assert sum(int(p["금액"]) for p in wages) == actual["지급액 계"]
            for field, amount in actual.items():
                assert amount == int(record[field]), (row["사번"], field, amount, record[field])
                comparisons.append({"사번": row["사번"], "항목": field, "PDF": amount,
                                    "급여대장": int(record[field]), "차이": amount - int(record[field])})
            for key in ("지급액 계", "공제 계", "차인지급액"):
                assert int(row[key]) == actual[key]
            for page in pages:
                text = page.extract_text()
                assert DRAFT in text and "internal-id" not in text
                assert "주민등록번호" not in text and not re.search(r"\d{6}-\d{7}", text)
            full = "".join(page.extract_text() for page in pages)
            assert NAME in full and record["지급일"] in full and record["규칙 버전"] in full
            assert "\ufffd" not in full
    return comparisons


def test_independent_eight_employee_reconciliation(tmp_path):
    result = calculate(tmp_path)
    folder = export(result, tmp_path / "out")
    comparisons = reconcile(folder)
    assert len(listing(folder)) == 8 and len(comparisons) == 107
    book = load_workbook(next(folder.glob("*.xlsx")), data_only=True)
    try:
        for title in ("급여대장", "명세서목록"):
            csv_rows = read_csv(next(folder.glob(f"*_{title}.csv")))
            sheet = list(book[title].iter_rows(min_row=3, values_only=True))
            assert [["" if v is None else str(v) for v in row] for row in sheet] == [list(r.values()) for r in csv_rows]
    finally:
        book.close()
    by_id = {r["사번"]: r for r in result.ledger}
    assert by_id["I01"]["비과세 지급액"] == 200000  # shared meal cap, excess 110001
    assert by_id["I02"]["비과세 지급액"] == 600000  # car + two children; excess 150004
    assert [by_id["I03"][k] for k in DEDUCTIONS[2:6]] == [301237, 402349, 53219, 71357]
    assert by_id["I06"]["국민연금"] == 313020 and by_id["I06"]["건강보험"] == 4591740
    for eid, ending in (("I05", "항목끝"), ("I07", "계산끝")):
        pdf = PdfReader(next(folder.glob(f"*{eid}*.pdf")))
        assert len(pdf.pages) > 1
        assert ending in "".join(p.extract_text() for p in pdf.pages)


def test_cli_passes_display_name_and_reports_missing(tmp_path, capsys):
    from openhago.__main__ import main
    paths = write_inputs(tmp_path, compact_cases())
    args = ["--employees", str(paths[0]), "--payments", str(paths[1]), "--month", "2026-11",
            "--workplace", "demo", "--output", str(tmp_path / "out")]
    assert main(args) == 0
    assert "명세서 생성 0명 / 미생성 2명" in capsys.readouterr().out
    assert main(args + ["--workplace-name", NAME]) == 0
    assert "명세서 생성 2명 / 미생성 0명" in capsys.readouterr().out
    second = next((tmp_path / "out").glob("*r000002*"))
    assert listing(second)[0]["사업장"] == NAME


@pytest.mark.parametrize("name", [None, "", " \t "])
def test_display_name_missing_never_falls_back_to_id(tmp_path, name):
    folder = export(calculate(tmp_path), tmp_path / "out", name)
    assert not list(folder.glob("*.pdf"))
    assert all(r["사업장"] == "" and r["파일"] == "" and "사업장 표시 이름 누락" in r["누락 이유"]
               for r in listing(folder))


@pytest.mark.parametrize("code,field", [("P02", "출근일수"), ("P03", "근로시간"),
                                       ("P04", "근로시간"), ("P05", "근로시간"),
                                       ("P03", "단가"), ("P02", "계산식")])
def test_missing_methods_leave_reason_for_only_affected_employee(tmp_path, code, field):
    values = cases()
    next(p for p in values[1] if p["사번"] == "I01" and p["지급항목코드"] == code)[field] = ""
    folder = export(calculate(tmp_path, values), tmp_path / "out")
    rows = listing(folder)
    assert rows[0]["생성 상태"] == "미생성" and field + " 누락" in rows[0]["누락 이유"]
    assert "payments.csv" in rows[0]["누락 이유"] and "행" in rows[0]["누락 이유"]
    assert len(list(folder.glob("*.pdf"))) == 7


def test_identity_cells_have_distinct_rows(tmp_path):
    folder = export(calculate(tmp_path), tmp_path / "out")
    with pdfplumber.open(next(folder.glob("*I05*.pdf"))) as pdf:
        words = pdf.pages[0].extract_words()
        labels = [next(w for w in words if w["text"] == key) for key in ("사업장", "성명", "사번", "부서", "임금")]
        assert all(b["top"] - a["bottom"] >= 4 for a, b in zip(labels, labels[1:]))


def compact_cases():
    employees, payments = cases()
    return employees[:2], [p for p in payments if p["사번"] in ("I01", "I02")]


def test_independent_history_changes_and_name_correction(tmp_path):
    values = compact_cases()
    root = tmp_path / "out"
    result = calculate(tmp_path, values)
    first = export(result, root)
    saved = hashes(first)
    same = export(result, root)
    assert audit(same)["differences"][0]["항목"] == "금액 차이 없음"
    values[1][0]["금액"] = "2358019"  # +12341
    result = calculate(tmp_path, values)
    raw = audit(export(result, root))
    assert raw["input_changed"] and not raw["rules_changed"]
    assert next(r["차이"] for r in raw["differences"] if r["항목"] == "P01") == 12341
    rule_result = deepcopy(result)
    rule_result.audit["version"] = "independent-test-rule-v2"
    rule = audit(export(rule_result, root))
    assert rule["rules_changed"] and not rule["input_changed"]
    assert rule["differences"][0]["항목"] == "금액 차이 없음"
    values[1][0]["금액"] = "2358020"
    both = audit(export(calculate(tmp_path, values), root))
    assert both["rules_changed"] and both["input_changed"]
    name = audit(export(calculate(tmp_path, values), root, "주식회사 변경된가상회사"))
    assert name["statement_changed"] and not name["input_changed"] and not name["rules_changed"]
    assert name["differences"][0]["현재 값"] == "주식회사 변경된가상회사"
    reduced = (values[0][:1], [p for p in values[1] if p["사번"] == "I01"])
    removed = audit(export(calculate(tmp_path, reduced), root))
    assert any("사원 제외" in r["변경 구분"] and r["차이"] == -9876543 for r in removed["differences"])
    added = audit(export(calculate(tmp_path, values), root))
    assert any("사원 추가" in r["변경 구분"] and r["차이"] == 9876543 for r in added["differences"])
    assert hashes(first) == saved


def test_history_without_display_name_remains_readable(tmp_path):
    result = calculate(tmp_path, compact_cases())
    root = tmp_path / "out"
    first = export(result, root)
    path = next(first.glob("*_계산근거.json"))
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["history"]["workplace_name"]
    del document["history"]["statement_changed"]
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    old_snapshot = hashes(first)
    second = export(result, root)
    assert audit(second)["revision"] == 2 and audit(second)["statement_changed"]
    assert hashes(first) == old_snapshot


def child_export(result, root, ready, release, queue):
    import openhago.payroll_output as output
    original = output.write_workbook
    def wait_before_workbook(*args, **kwargs):
        ready.set()
        if not release.wait(30):
            raise TimeoutError("test did not release writer")
        return original(*args, **kwargs)
    output.write_workbook = wait_before_workbook
    try:
        queue.put(("ok", str(export(result, root))))
    except Exception as exc:
        queue.put(("error", repr(exc)))


@pytest.mark.parametrize("terminate", [False, True])
def test_real_overlapping_processes_and_abrupt_failure(tmp_path, terminate):
    result = calculate(tmp_path, compact_cases())
    root = tmp_path / "out"
    first = export(result, root)
    before = hashes(first)
    context = multiprocessing.get_context("spawn")
    ready, release, queue = context.Event(), context.Event(), context.Queue()
    process = context.Process(target=child_export, args=(result, root, ready, release, queue))
    process.start()
    try:
        assert ready.wait(20)
        with pytest.raises(CalculationError, match="작업 중"):
            export(result, root)
        assert len(list(root.glob("internal-id_*"))) == 1 and hashes(first) == before
        if terminate:
            process.terminate()
            process.join(10)
            assert not process.is_alive()
            assert len(list(root.glob("internal-id_*"))) == 1 and hashes(first) == before
            # Documented recovery only after confirmed process exit; all paths are test-owned.
            import shutil
            for stage in root.glob(".openhago-*"):
                assert stage.resolve().parent == root.resolve()
                shutil.rmtree(stage)
            (root / ".internal-id_2026-11.lock").unlink()
        else:
            release.set()
            status, path = queue.get(timeout=20)
            assert status == "ok", path
            assert audit(Path(path))["revision"] == 2
        retry = export(result, root)
        assert audit(retry)["revision"] == (2 if terminate else 3)
        assert hashes(first) == before
    finally:
        # A forcibly terminated process can leave its Event's internal lock held.
        # Never touch its synchronization primitives after confirmed termination.
        if process.is_alive():
            release.set()
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(10)
        queue.close()
