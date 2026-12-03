from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
import csv
import hashlib
import json
import shutil
import subprocess
import sys

import pytest

from openhago import CalculationError, WithholdingTable, calculate

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "withholding"


@pytest.mark.parametrize("wage,family,children,ratio,tax,deduction,scaled,income,local", [
    (3500000, 1, 0, 100, 127220, 0, 127220, 127220, 12720),
    (3510000, 3, 1, 80, 62460, 20830, 33304, 33300, 3330),
    (3519000, 4, 2, 120, 49340, 45830, 4212, 4210, 420),
])
def test_doc_9_2_employees(wage, family, children, ratio, tax, deduction, scaled, income, local):
    r = calculate(wage, family, children, date(2026, 11, 30), ratio)
    assert (r.income_tax, r.local_income_tax) == (income, local)
    assert r.version == "2026-03"
    assert r.table_interval == (3500000, 3520000)
    assert (r.table_tax, r.child_deduction, r.after_ratio) == (tax, deduction, scaled)
    assert r.after_child_deduction == tax - deduction
    assert r.income_after_truncation == income
    assert r.local_before_truncation == Fraction(income, 10)
    assert not r.small_amount_non_collection
    assert r.source_url.startswith("https://law.go.kr/")
    assert r.table_sha256 == hashlib.sha256((DATA / "table.csv").read_bytes()).hexdigest()
    assert r.formula_interval is None
    with (DATA / "table.csv").open(encoding="utf-8", newline="") as f:
        source_row = list(csv.reader(f))[r.table_csv_row - 1]
    assert source_row[0] == r.version
    assert tuple(map(int, source_row[3:])) == r.family_taxes


def test_doc_9_2_tax_totals_only():
    rows = [calculate(3500000, 1, 0, "2026-11-30"),
            calculate(3510000, 3, 1, "2026-11-30", 80),
            calculate(3519000, 4, 2, "2026-11-30", 120)]
    assert sum(r.income_tax for r in rows) == 164730
    assert sum(r.local_income_tax for r in rows) == 16470


@pytest.mark.parametrize("wage,family,tax", [
    (3499999, 1, 124770), (3500000, 1, 127220), (3520000, 1, 129660),
    (3000000, 1, 74350), (5000000, 3, 237850),
])
def test_doc_9_3_table_examples(wage, family, tax):
    assert calculate(wage, family, 0, "2026-11-30").table_tax == tax


def test_doc_9_3_child_deduction_zero_floor():
    r = calculate(3500000, 4, 3, "2026-03-01")
    assert (r.table_tax, r.child_deduction) == (49340, 79160)
    assert (r.after_child_deduction, r.income_tax, r.local_income_tax) == (0, 0, 0)


def test_doc_9_3_february_employee_c():
    r = calculate(3519000, 4, 2, "2026-02-28", 120)
    assert (r.version, r.child_deduction, r.after_ratio, r.income_tax) == ("2026-01", 29160, 24216, 24210)
    assert calculate(3519000, 4, 2, "2026-03-01", 120).income_tax == 4210


@pytest.mark.parametrize("day", ["2026-02-28", "2026-03-01"])
@pytest.mark.parametrize("wage,family,scaled,truncated,income,local,small", [
    (1730000, 3, 992, 990, 0, 0, True),
    (1075000, 1, 1000, 1000, 1000, 100, False),
])
def test_doc_9_3_small_amount_threshold(day, wage, family, scaled, truncated, income, local, small):
    r = calculate(wage, family, 0, day, 80)
    assert r.after_ratio == scaled
    assert r.income_after_truncation == truncated
    assert r.small_amount_non_collection is small
    assert (r.income_tax, r.local_income_tax) == (income, local)


# Former four deferred insurance/meal cases now run in test_payroll.py.


@pytest.mark.parametrize("day,version,deductions", [
    ("2026-01-01", "2026-01", (0, 12500, 29160, 54160, 79160)),
    ("2026-02-27", "2026-01", (0, 12500, 29160, 54160, 79160)),
    ("2026-02-28", "2026-01", (0, 12500, 29160, 54160, 79160)),
    ("2026-03-01", "2026-03", (0, 20830, 45830, 79160, 112490)),
    ("2026-12-31", "2026-03", (0, 20830, 45830, 79160, 112490)),
])
def test_version_date_not_promulgation_day(day, version, deductions):
    for children, deduction in enumerate(deductions):
        r = calculate(5000000, 5, children, day)
        assert (r.version, r.child_deduction) == (version, deduction)


def test_every_table_interval_and_family_column():
    # All lower/upper-minus-one boundaries, all 11 columns, both original editions.
    with (DATA / "table.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        lower, upper = int(row["구간 하한"]), int(row["구간 상한"])
        day = row["판 번호"] + "-01"
        for family in range(1, 12):
            for wage in (lower, upper - 1):
                result = calculate(wage, family, 0, day)
                assert result.table_interval == (lower, upper)
                assert result.table_tax == int(row[f"가족 {family}명"])


@pytest.mark.parametrize("family", [12, 13, 20, 100])
@pytest.mark.parametrize("wage", [3500000, 10000000, 10000001, 28000001, 100000000])
def test_families_over_eleven(family, wage):
    ten = calculate(wage, 10, 0, "2026-03-01")
    eleven = calculate(wage, 11, 0, "2026-03-01")
    r = calculate(wage, family, 0, "2026-03-01")
    adjustment = (ten.table_tax - eleven.table_tax) * (family - 11)
    assert r.family_adjustment == adjustment
    assert r.table_tax == eleven.table_tax - adjustment
    assert r.after_child_deduction == max(0, r.table_tax)
    assert r.income_tax >= 0


@pytest.mark.parametrize("wage,tax,interval", [
    (10000000, "1507400", None),
    (10000001, "1532400.343", (10000000, 14000000)),
    (14000000, "2904400", (10000000, 14000000)),
    (14000001, "2904400.3724", (14000000, 28000000)),
    (28000000, "8118000", (14000000, 28000000)),
    (28000001, "8118000.392", (28000000, 30000000)),
    (30000000, "8902000", (28000000, 30000000)),
    (30000001, "8902000.4", (30000000, 45000000)),
    (45000000, "14902000", (30000000, 45000000)),
    (45000001, "14902000.42", (45000000, 87000000)),
    (87000000, "32542000", (45000000, 87000000)),
    (87000001, "32542000.45", (87000000, None)),
    (100000000, "38392000", (87000000, None)),
])
@pytest.mark.parametrize("day", ["2026-02-28", "2026-03-01"])
def test_high_income_all_brackets(wage, tax, interval, day):
    r = calculate(wage, 1, 0, day)
    assert r.table_tax == Fraction(tax)
    assert r.formula_interval == interval
    assert r.table_interval == (10000000, 10000001)
    assert r.income_tax == int(Fraction(tax) // 10) * 10


def test_no_intermediate_rounding_in_high_income_formula():
    r = calculate(14000001, 4, 2, "2026-03-01", 120)
    assert r.after_ratio == Fraction("3026412.44688")
    assert (r.income_tax, r.local_before_truncation, r.local_income_tax) == (3026410, 302641, 302640)


@pytest.mark.parametrize("wage", [0, 1, 769999, -1, 3500000.0, "3500000", True, None])
def test_unverified_or_invalid_wage_stops(wage):
    with pytest.raises(CalculationError):
        calculate(wage, 1, 0, "2026-03-01")


@pytest.mark.parametrize("family,children,ratio", [
    (0, 0, 100), (-1, 0, 100), (1.0, 0, 100), (True, 0, 100),
    (1, -1, 100), (1, 1, 100), (2, 3, 100), (2, 1.0, 100),
    (2, True, 100), (1, 0, 90), (1, 0, 100.0), (1, 0, True),
])
def test_invalid_family_children_or_ratio_stops(family, children, ratio):
    with pytest.raises(CalculationError):
        calculate(3500000, family, children, "2026-03-01", ratio)


@pytest.mark.parametrize("day", ["2025-12-31", "2027-01-01", "2026-02-29", "2026-3-1", None, datetime(2026, 3, 1)])
def test_unsupported_or_ambiguous_dates_stop(day):
    with pytest.raises(CalculationError):
        calculate(3500000, 1, 0, day)


def test_dash_cells_are_zero_with_provenance():
    r = calculate(770000, 1, 0, "2026-03-01")
    audit = json.loads((DATA / "audit.json").read_text(encoding="utf-8"))
    assert (r.table_tax, r.income_tax, r.local_income_tax) == (0, 0, 0)
    assert {"row": 1, "lower_won": 770000, "family": 1, "pdf_page": 2} in audit["versions"][r.version]["dash_cells"]


@pytest.fixture
def copied_data(tmp_path):
    for name in ("table.csv", "versions.csv", "formulas.csv"):
        shutil.copyfile(DATA / name, tmp_path / name)
    return tmp_path


def test_modified_table_hash_stops(copied_data):
    with (copied_data / "table.csv").open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(CalculationError, match="SHA-256"):
        WithholdingTable(copied_data)


def test_missing_formula_stops(copied_data):
    path = copied_data / "formulas.csv"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:-1]), encoding="utf-8", newline="")
    with pytest.raises(CalculationError, match="Incomplete high-income"):
        WithholdingTable(copied_data)


def test_missing_data_stops(tmp_path):
    with pytest.raises(CalculationError):
        WithholdingTable(tmp_path)


def test_regeneration_is_byte_identical_and_independently_audited(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_withholding.py"),
                    "--output", str(tmp_path)], check=True, cwd=ROOT)
    for name in ("table.csv", "versions.csv", "formulas.csv", "audit.json"):
        assert (tmp_path / name).read_bytes() == (DATA / name).read_bytes()
    audit = json.loads((tmp_path / "audit.json").read_text(encoding="utf-8"))
    assert audit["between_versions"]["body_equal_excluding_version_id"]
    assert audit["between_versions"]["different_cells"] == 0
    for record in audit["versions"].values():
        assert record["different_cells"] == record["gap_or_overlap_count"] == 0
        assert record["compared_tax_cells"] == record["rows"] * 11
