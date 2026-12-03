"""2026-12-02 official UI observations, not generated tax/insurance answers.

Known disagreements are asserted explicitly, never converted into agreement.
See docs/12 for evidence, legal interpretations, and unresolved U7 limitations.
"""
from collections import Counter
import csv
from fractions import Fraction
import json
import re

import pytest

from openhago import calculate
from openhago.payroll import calculate_payroll, WARNING, DRAFT, EMPLOYMENT_NOTE
from scripts.compare_official_calculators import compare, INPUT, EVIDENCE, read_json
from scripts.extract_official_observations import tax_values, insurance_value, money

with (EVIDENCE / "comparison.csv").open(encoding="utf-8-sig", newline="") as f:
    FROZEN = list(csv.DictReader(f))


@pytest.fixture(scope="module")
def current():
    return {(r["employee"], r["source"], r["item"], str(r["ratio"])): r for r in compare()}


@pytest.mark.parametrize("expected", FROZEN, ids=[
    f'{r["employee"]}-{r["source"]}-{r["item"]}-{r["ratio"]}' for r in FROZEN])
def test_frozen_employee_item_comparison(current, expected):
    key = (expected["employee"], expected["source"], expected["item"], expected["ratio"])
    actual = current[key]
    for field in ("program", "calculator", "difference"):
        assert actual[field] == int(expected[field])
    for field in ("primary", "classification", "reason"):
        assert actual[field] == expected[field]


def test_capture_coverage_and_expected_disagreements(current):
    rows = list(current.values())
    primary = [r for r in rows if r["primary"] == "Y"]
    assert len(rows) == 312 and len(primary) == 144
    assert Counter(r["classification"] for r in rows) == {
        "일치": 301, "계산기가 개정 전 기준": 6, "원인 미확인": 5}
    assert Counter(r["employee"] for r in primary) == {f"F{i:02}": 6 for i in range(1, 25)}
    cases = json.loads((INPUT / "cases.json").read_text(encoding="utf-8"))
    assert {c["family"] for c in cases} == set(range(1, 7))
    assert {c["children"] for c in cases} == set(range(4))
    assert {c["ratio"] for c in cases} == {80, 100, 120}
    assert {c["meal"] for c in cases} == {0, 200000}


def test_observed_tax_values_are_present_in_accepted_ui_results():
    snapshots = read_json("hometax-snapshots.json")
    assert len(snapshots) == 24
    assert [v for o in snapshots for v in tax_values(o)] == read_json("hometax-values.json")
    assert all("2026년 03월 1일" in o["tree"] for o in snapshots)


def test_observed_insurance_values_are_present_in_ui_results():
    snapshots = read_json("4insure-snapshots.json")
    cases = {c["employee"]: c for c in json.loads((INPUT / "cases.json").read_text(encoding="utf-8"))}
    for snapshot in snapshots:
        field = "pension_base" if snapshot["source"] == "4insure-pension" else "wage"
        assert snapshot["input"] == cases[snapshot["employee"]][field]
        # The separate pension tab rewrites these inputs to the bounded,
        # thousand-truncated base; preserve the observed accepted input too.
        normalized_inputs = {("F01", "4insure-pension"): 410000,
                             ("F03", "4insure-pension"): 410000}
        accepted = normalized_inputs.get((snapshot["employee"], snapshot["source"]), snapshot["input"])
        assert insurance_value(snapshot, "월 급여 입력") == accepted
    pension = {o["employee"]: o for o in snapshots if o["source"] == "4insure-pension"}
    all_tabs = {o["employee"]: o for o in snapshots if o["source"] == "4insure-all"}
    for o in read_json("4insure-values.json"):
        s = all_tabs[o["employee"]]
        assert insurance_value(pension.get(o["employee"], s), "국민연금 근로자 부담금") == o["pension"]
        for field, label in [("health", "건강보험 근로자 부담금"), ("care", "건강보험 장기요양 근로자 부담금"), ("employment", "고용보험 근로자 부담금")]:
            assert insurance_value(s, label) == o[field]
    comwel = {o["employee"]: o for o in read_json("comwel-snapshots.json")}
    for o in read_json("comwel-values.json"):
        s = comwel[o["employee"]]
        assert insurance_value(s, "보수총액") == s["input"]
        assert insurance_value(s, "근로자 실업급여1") == o["employment"]
        assert insurance_value(s, "실업급여 근로자 부담금(원)") == o["employment"]
    nhis = {o["employee"]: o for o in read_json("nhis-snapshots.json")}
    for o in read_json("nhis-values.json"):
        s = nhis[o["employee"]]
        text = s["visible_body"]
        assert money(re.search(r'보수월액\(월 기준\)\s+([\d,]+)원', text)[1]) == s["input"]
        pair = re.search(r'건강보험료\s+([\d,]+)원\s+장기요양보험료\s+([\d,]+)원', text)
        assert tuple(map(money, pair.groups())) == (o["health"], o["care"])
        assert o["health"] + o["care"] == o["total"]


def test_small_amount_disagreement_does_not_disable_non_collection():
    below = calculate(1060000, 1, 0, "2026-11-30", ratio=80)
    boundary = calculate(1075000, 1, 0, "2026-11-30", ratio=80)
    assert below.income_after_truncation == 830  # Hometax's displayed amount.
    assert below.small_amount_non_collection
    assert (below.income_tax, below.local_income_tax) == (0, 0)
    assert not boundary.small_amount_non_collection
    assert (boundary.income_tax, boundary.local_income_tax) == (1000, 100)


def test_two_official_care_calculators_show_different_ratio_versions():
    nhis = {o["employee"]: o for o in read_json("nhis-values.json")}
    differences = set()
    for o in read_json("4insure-values.json"):
        # Independent exact arithmetic explains observed old/new versions.
        assert o["care"] == int(Fraction(o["health"] * 9448, 71900) // 10) * 10
        assert nhis[o["employee"]]["care"] == int(Fraction(o["health"] * 1314, 10000) // 10) * 10
        if o["care"] != nhis[o["employee"]]["care"]:
            differences.add(o["employee"])
    assert differences == {"F06", "F07", "F16", "F17", "F21", "F22"}


def test_official_comparison_marks_employment_rounding_as_note_only():
    result = calculate_payroll(INPUT / "employees.csv", INPUT / "payments.csv", "2026-11")
    assert len(result.ledger) == 24
    for row in result.ledger:
        assert row["검증 상태"] == DRAFT and row["미확인 규칙"] == ""
        assert row["참고 안내"] == (EMPLOYMENT_NOTE if row["고용보험"] > 0 else "")
        assert row["국민연금 출처"] != "고지액"
    cases = {c["employee"]: c for c in json.loads((INPUT / "cases.json").read_text(encoding="utf-8"))}
    for row in result.ledger:
        c = cases[row["사번"]]
        assert (row["조회 월급여액"], row["비과세 지급액"], row["가족 수"], row["자녀 수"], row["비율"]) == (
            c["wage"], c["meal"], c["family"], c["children"], c["ratio"])
    assert result.a01["④ 인원"] == 24
    assert result.a01["⑤ 총지급액"] == 125278799
    assert result.a01["⑥ 소득세 등"] == 11394490
