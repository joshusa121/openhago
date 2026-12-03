"""Offline comparison of fictional payroll with frozen official UI observations.

Run: python -m scripts.compare_official_calculators --output outputs/comparison.csv
An expected difference remains a difference; this does not certify payroll use.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from openhago import calculate
from openhago.payroll import calculate_payroll

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/payroll/official-comparison"
EVIDENCE = ROOT / "docs/evidence/official-comparison"
CARE_OLD = {"F06", "F07", "F16", "F17", "F21", "F22"}
COMWEL_UNRESOLVED = {"F04", "F10", "F20"}


def read_json(name):
    return json.loads((EVIDENCE / name).read_text(encoding="utf-8"))


def compare():
    cases = {c["employee"]: c for c in json.loads((INPUT / "cases.json").read_text(encoding="utf-8"))}
    payroll = calculate_payroll(INPUT / "employees.csv", INPUT / "payments.csv", "2026-11")
    ledger = {r["사번"]: r for r in payroll.ledger}
    rows = []

    def add(eid, source, item, ratio, program, observed, primary):
        difference = program - observed
        classification, reason = "일치", ""
        if difference:
            classification = "원인 미확인"
            if source == "4insure" and item == "장기요양" and eid in CARE_OLD:
                classification, reason = "계산기가 개정 전 기준", "2026-11 반올림 비율 미반영; NHIS는 프로그램과 일치"
            elif source == "hometax" and eid == "F01" and ratio == 80:
                reason = "소액 부징수 전 표시와 일치; 계산기 표시 범위에 관한 직접 설명 미확보"
            elif source == "comwel" and eid in COMWEL_UNRESOLVED:
                reason = "같은 숫자의 부과고지 계산액이 10원 큼; 원천공제 단수 U7 미확인 유지"
            else:
                reason = "새 차이: 재검토 필요"
        rows.append(dict(employee=eid, source=source, item=item, ratio=ratio,
                         primary="Y" if primary else "N", program=program,
                         calculator=observed, difference=difference,
                         classification=classification, reason=reason))

    for o in read_json("hometax-values.json"):
        c = cases[o["employee"]]
        tax = calculate(c["wage"], c["family"], c["children"], "2026-11-30", ratio=o["ratio"])
        for item, field in [("소득세", "income_tax"), ("지방소득세", "local_income_tax")]:
            primary = o["ratio"] == c["ratio"]
            amount = ledger[c["employee"]][item] if primary else getattr(tax, field)
            add(c["employee"], "hometax", item, o["ratio"], amount, o[field], primary)
    for source, items in [
        ("4insure", [("국민연금", "pension"), ("건강보험", "health"), ("장기요양", "care"), ("고용보험", "employment")]),
        ("nhis", [("건강보험", "health"), ("장기요양", "care")]),
        ("comwel", [("고용보험", "employment")]),
    ]:
        for o in read_json(source + "-values.json"):
            for item, field in items:
                add(o["employee"], source, item, "", ledger[o["employee"]][item], o[field], source == "4insure")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rows = compare()
    for name, subset in [("primary", [r for r in rows if r["primary"] == "Y"]), ("all", rows)]:
        print(name, len(subset), dict(Counter(r["classification"] for r in subset)))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
