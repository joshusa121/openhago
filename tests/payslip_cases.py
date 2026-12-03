"""Independent fictional inputs; no implementation example or shared golden fixture."""
import csv
import json
from pathlib import Path

from openhago.payroll_input import (EMPLOYEE_REQUIRED, EMPLOYEE_OPTIONAL,
                                   PAYMENT_REQUIRED, PAYMENT_OPTIONAL)


def cases():
    employees, payments = [], []
    bases = [2345678, 9876543, 150000000, 880001, 3210987, 888888888888888, 4000000, 1111123]
    for number, base in enumerate(bases, 1):
        eid = f"I{number:02}"
        insured = number not in (4, 8)
        employee = dict.fromkeys(EMPLOYEE_REQUIRED + EMPLOYEE_OPTIONAL, "")
        employee.update({"사번": eid, "성명": f"가상검증{number}", "부서": "독립검증팀",
                         "입사일": "2020-02-01", "고용형태": "상용", "거주자 여부": "Y",
                         "주/종 근무지": "주", "공제대상가족수": "3" if number == 2 else "1",
                         "공제대상자녀수": "2" if number == 2 else "0", "지급일": "2026-11-23",
                         "보험월": "2026-11", "국민연금 가입": "Y" if insured else "N",
                         "국민연금 납부예외": "N", "건강보험 자격": "Y" if insured else "N",
                         "장기요양 가입 제외": "N", "장기요양 경감": "N",
                         "고용보험 피보험": "Y" if insured else "N",
                         "실업급여 부과 대상": "Y" if insured else "N", "예외사항": "없음"})
        if insured:
            for kind in ("국민연금", "건강보험"):
                employee[kind + " 기준액"] = str(base)
                employee[kind + " 적용월"] = "2026-07"
        if number == 3:
            for kind, value in zip(("국민연금", "건강보험", "장기요양", "고용보험"),
                                   (301237, 402349, 53219, 71357), strict=True):
                employee[kind + " 고지액"] = str(value)
        if number == 5:
            employee["성명"] = "가상긴이름" * 10
            employee["부서"] = "가상서비스운영연구개발팀" * 12
        employees.append(employee)

        def add(code, amount, label, **extra):
            row = dict.fromkeys(PAYMENT_REQUIRED + PAYMENT_OPTIONAL, "")
            row.update({"사번": eid, "귀속월": "2026-11", "지급항목코드": code,
                        "항목명": label, "금액": str(amount), "과세구분": "과세", "A01 포함": "Y",
                        "예외사항": "없음", "현금 지급": "Y", "학자금 여부": "N",
                        "특수비과세 대상": "N", "계산유형": "고정"})
            row.update(extra)
            payments.append(row)
            return row

        def exempt(code, amount, label, kind, **extra):
            return add(code, amount, label, **{"과세구분": "비과세", "법적 근거": kind,
                "요건 확인": "Y", "한도 유형": "자녀별월" if code == "P10" else "월",
                "한도 집계 키": kind, "적용기간": "2026-11", "국민연금 보수 포함": "N",
                "건강보험 보수 포함": "N", "고용보험 보수 포함": "N", **extra})

        add("P01", base, "기본급")
        if number in (1, 7):
            add("P02", 175000, "출근수당", **{"계산유형": "일수", "출근일수": "7", "단가": "25000", "계산식": "7 * 25000"})
            for code, label, quantity, rate in (("P03", "연장수당", "5", 18750),
                                               ("P04", "야간수당", "3", 7500),
                                               ("P05", "휴일수당", "8", 18750)):
                add(code, int(quantity) * rate, label, **{"계산유형": "시간", "근로시간": quantity,
                                                        "단가": str(rate), "계산식": f"{quantity} * {rate}"})
        if number in (1, 4, 7):
            exempt("P07", 199999 if number == 4 else 260001, "식대", "법12③러", **{"식사 제공": "N"})
        if number == 1:
            exempt("P12", 50000, "추가식대", "법12③러", **{"식사 제공": "N"})
        if number in (2, 7):
            exempt("P08", 300001, "자가운전보조", "영12③", **{"A01 포함": "N", "본인 차량": "Y",
                "직접 운전": "Y", "업무 이용": "Y", "실제 여비 대체": "Y", "사업체 규정": "Y"})
            exempt("P10", 450003, "보육수당", "법12③머2)", **{"보육자녀내역": json.dumps([
                {"id": "CH1", "birth_date": "2021-02-03", "amount": 250002},
                {"id": "CH2", "birth_date": "2023-04-05", "amount": 200001}])})
            add("P12", 91234, "성과직무수당")
        if number in (1, 2, 7):
            add("D01", -32109 if number == 1 else -76543, "동의된 사내대여금 상환",
                **{"과세구분": "공제", "A01 포함": "N"})
        if number == 5:
            add("P12", 432109, "긴 항목명 검증 " * 260 + "항목끝")
        if number == 7:
            next(p for p in payments if p["사번"] == eid and p["지급항목코드"] == "P02")["계산식"] += (
                "\n가상 출근기록 및 계산 근거 확인" * 100 + "\n계산끝")
    return employees, payments


def write_inputs(folder, values=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    values = cases() if values is None else values
    paths = []
    for name, rows in zip(("employees.csv", "payments.csv"), values, strict=True):
        path = folder / name
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        paths.append(path)
    return paths


if __name__ == "__main__":
    write_inputs(Path(__file__).parent / "fixtures" / "payslip_independent")
