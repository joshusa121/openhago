"""Rebuild only fictional inputs; never generate calculator observations."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "examples/payroll/official-comparison"
# wage, family (self included), eligible children, ratio, pension reported base
CASES = [
    (1060000, 1, 0, 80, 409999),
    (1075000, 1, 0, 80, 410000),
    (1500000, 2, 0, 100, 410999),
    (1999999, 3, 1, 120, 411000),
    (2000000, 4, 2, 80, 2000000),
    (2004800, 5, 3, 100, 2004800),
    (2009000, 6, 3, 120, 2009000),
    (2500000, 2, 1, 80, 2500000),
    (3000000, 3, 0, 100, 3000000),
    (3499999, 1, 0, 100, 3499999),
    (3500000, 1, 0, 100, 3500000),
    (3510000, 3, 1, 80, 3510000),
    (3519000, 4, 2, 120, 3519000),
    (3520000, 1, 0, 100, 3520000),
    (4000000, 4, 3, 120, 4000000),
    (5000000, 5, 2, 80, 5000000),
    (6590000, 6, 3, 100, 6590000),
    (6591000, 2, 1, 120, 6591000),
    (8000000, 3, 1, 80, 8000000),
    (9999999, 4, 2, 100, 9999999),
    (10000000, 5, 3, 120, 10000000),
    (10000001, 6, 0, 80, 10000001),
    (14000000, 2, 1, 100, 14000000),
    (14000001, 3, 2, 120, 14000001),
]


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    with (ROOT / "examples/payroll/employees.csv").open(encoding="utf-8-sig") as f:
        employee = next(csv.DictReader(f))
    with (ROOT / "examples/payroll/payments.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
        salary, meal = rows[:2]
    employees, payments, manifest = [], [], []
    for i, (wage, family, children, ratio, pension) in enumerate(CASES, 1):
        eid = f"F{i:02}"
        e = dict(employee)
        e.update({"사번": eid, "성명": f"가상대조{i:02}", "공제대상가족수": family,
                  "공제대상자녀수": children, "원천징수비율": ratio,
                  "신청 제출일": "2026-01-01" if ratio != 100 else "",
                  "적용 시작일": "2026-01-01" if ratio != 100 else "",
                  "국민연금 기준액": pension, "건강보험 기준액": wage})
        employees.append(e)
        payments.append(dict(salary, **{"사번": eid, "금액": wage}))
        meal_amount = 200000 if i % 2 else 0
        if meal_amount:
            payments.append(dict(meal, **{"사번": eid, "금액": meal_amount}))
        manifest.append(dict(employee=eid, wage=wage, family=family, children=children,
                             ratio=ratio, pension_base=pension, health_base=wage,
                             employment_base=wage, meal=meal_amount))
    for name, rows in [("employees", employees), ("payments", payments)]:
        with (DEST / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    (DEST / "cases.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
