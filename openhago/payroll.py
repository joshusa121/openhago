"""Monthly payroll orchestration; rule source is docs/01, not input labels."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from fractions import Fraction
import json
from pathlib import Path
import re

from . import insurance
from .payroll_input import (EMPLOYEE_REQUIRED, EMPLOYEE_OPTIONAL, PAYMENT_REQUIRED,
                            PAYMENT_OPTIONAL, read_rows, validate_employees)
from .withholding import CalculationError, calculate

VERSION = "payroll-2026.5-low-wage-20261205"
WARNING = "미확인·신고 사용 불가"
DRAFT = "초안·사람 확정 전"
# 사용자 결정(2026-12-03): 이 한 가지 때문에는 '미확인·신고 사용 불가'를 붙이지 않고 안내만 붙인다.
EMPLOYMENT_NOTE = "고용보험 원천공제 10원 미만 절사: 위하고·근로복지공단 계산기와 같으나 직접 법령 근거 미확인(질의 중)"
CODES = tuple(f"P{i:02}" for i in range(1, 13)) + ("D01",)
SOURCES = {
    "R1": ["https://www.law.go.kr/법령/소득세법/제86조",
           "https://www.nts.go.kr/nts/cm/cntnts/cntntsView.do?mi=2289&cntntsId=7701"],
    "R2": ["https://www.law.go.kr/lsLawLinkInfo.do?chrClsCd=010202&lsJoLnkSeq=1000226371",
           "https://law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1000577035",
           "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1030471335"],
    "R3": ["https://law.go.kr/LSW/lsRvsDocInfoR.do?chrClsCd=010202&lsiSeq=270511",
           "https://nps.or.kr/pnsinfo/ntpsklg/getOHAF0038M0.do?menuId=MN24001113&tab=tab5"],
    "R4": ["https://www.nhis.or.kr/lm/lmxsrv/law/lawFullContent.do?SEQ=39",
           "https://www.nhis.or.kr/lm/lmxsrv/law/lawFullContent.do?SEQ=27&SEQ_HISTORY=",
           "https://www.4insure.or.kr/pbiz/ntcn/inscSmlCalcView.do"],
    "R5": ["https://law.go.kr/LSW/lsRvsDocInfoR.do?lsiSeq=286217",
           "https://www.nhis.or.kr/lm/lmxsrv/law/lawFullContent.do?SEQ=30",
           "https://www.4insure.or.kr/pbiz/ntcn/inscSmlCalcView.do"],
    "R6": ["https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1031431105",
           "https://law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lspttninfSeq=56765",
           "https://www.law.go.kr/법령/고용보험및산업재해보상보험의보험료징수등에관한법률시행령/제19조"],
    "R7": ["https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1001059372",
           "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1018095149",
           "https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1033237287"],
    "A01": ["https://www.law.go.kr/LSW/flDownload.do?flSeq=164462493",
            "https://law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1022789017"],
}


def serializable(value):
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {k: serializable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [serializable(v) for v in value]
    return value


@dataclass
class PayrollResult:
    month: str
    ledger: list[dict]
    totals: dict
    a01: dict
    local: dict
    audit: dict
    normalized: list[dict]
    unverified: list[str]
    notes: list = field(default_factory=list)

    @property
    def status(self):
        return WARNING if self.unverified else DRAFT


def normalize_payments(rows, employees, month):
    seen = set()
    remaining = {}
    child_dates = {}
    result = []
    # Stable source order allocates exemptions among aliases; total is order independent.
    for row in rows:
        eid, code = row.required("사번"), row.choice("지급항목코드", CODES)
        if eid not in employees:
            row.fail("사번", "사원 명부에 없는 사번")
        if (eid, code) in seen:
            row.fail("지급항목코드", "같은 사원·코드 중복")
        seen.add((eid, code))
        row.required("항목명")
        if row.month("귀속월") != month:
            row.fail("귀속월", "한 파일 한 귀속월; 실행월과 불일치")
        for field, expected in (("예외사항", "없음"), ("현금 지급", "Y"),
                                ("학자금 여부", "N"), ("특수비과세 대상", "N")):
            if row.required(field) != expected:
                row.fail(field, "지원하지 않는 예외 또는 확인 누락")
        if code in ("P06", "P09", "P11"):
            row.fail("지급항목코드", "상여/출산지원/연구보조비는 별도 명세·U13 확인 전 중단")
        if row.get("표 조회 제외액") and row.integer("표 조회 제외액") != 0:
            row.fail("표 조회 제외액", "학자금 등 표 조회 제외 선택은 지원하지 않음")
        mode = row.choice("계산유형", ("고정", "일수", "시간"))
        if code in ("P03", "P04", "P05") and mode != "시간":
            row.fail("계산유형", "연장/야간/휴일은 근로시간·계산식·단가 필요")
        if mode != "고정":
            quantity = "출근일수" if mode == "일수" else "근로시간"
            # Missing statement evidence excludes this employee's PDF, not the
            # already supplied wage amount. Invalid supplied numbers still stop.
            if row.get(quantity) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", row.get(quantity)):
                row.fail(quantity, "음수가 아닌 십진수 필요")
            if row.get("단가"):
                row.integer("단가")
        amount = row.integer("금액", -999_999_999_999_999 if code == "D01" else 0)
        if code == "D01" and amount > 0:
            row.fail("금액", "D01은 0 이하")
        taxation = row.choice("과세구분", ("과세", "비과세", "공제"))
        declared_a01 = row.choice("A01 포함", ("Y", "N"))
        exempt, kind, allocations = 0, "", []
        if code == "D01":
            if taxation != "공제" or declared_a01 != "N":
                row.fail("과세구분", "D01은 공제, A01 제외")
        elif taxation == "공제":
            row.fail("과세구분", "P코드는 지급 항목")
        elif taxation == "비과세":
            kind = row.choice("법적 근거", ("법12③러", "영12③", "법12③머2)"))
            expected_kind = {"P07": "법12③러", "P08": "영12③", "P10": "법12③머2)"}
            if code != "P12" and expected_kind.get(code) != kind:
                row.fail("법적 근거", "코드와 법적 종류 불일치; 추가 동종 항목은 P12 사용")
            eligible = row.choice("요건 확인", ("Y", "N")) == "Y"
            period = row.month("적용기간")
            if period != month:
                row.fail("적용기간", "비과세 적용기간과 지급월 불일치")
            expected_type = "자녀별월" if kind == "법12③머2)" else "월"
            if row.required("한도 유형") != expected_type or row.required("한도 집계 키") != kind:
                row.fail("한도 집계 키", "법정 집계 키/한도 유형 불일치 (임의 한도 금지)")
            for field in ("국민연금 보수 포함", "건강보험 보수 포함", "고용보험 보수 포함"):
                if row.choice(field, ("Y", "N")) != "N":
                    row.fail(field, "지원 비과세 종류는 비과세분 보험 보수 제외; 초과 과세분은 포함")
            if kind == "법12③러":
                qualifies = row.choice("식사 제공", ("Y", "N")) == "N"
                parts = [("전체", amount)]
            elif kind == "영12③":
                flags = [row.choice(f, ("Y", "N")) == "Y" for f in
                         ("본인 차량", "직접 운전", "업무 이용", "실제 여비 대체", "사업체 규정")]
                qualifies = all(flags)
                parts = [("전체", amount)]
            else:
                try:
                    children = json.loads(row.required("보육자녀내역"))
                    if not isinstance(children, list) or not children:
                        raise ValueError
                    parts, ids = [], set()
                    for child in children:
                        if set(child) != {"id", "birth_date", "amount"}:
                            raise ValueError
                        ident, value = child["id"], child["amount"]
                        birth = date.fromisoformat(child["birth_date"])
                        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9]{1,20}", ident):
                            raise ValueError
                        if ident in ids or type(value) is not int or value < 0:
                            raise ValueError
                        # As of tax-year opening: no future birth, age <= 6.
                        if not date(2019, 1, 2) <= birth <= date(2026, 1, 1):
                            raise ValueError
                        if (eid, ident) in child_dates and child_dates[eid, ident] != birth:
                            raise ValueError
                        child_dates[eid, ident] = birth
                        ids.add(ident)
                        parts.append((ident, value))
                    if sum(value for _, value in parts) != amount:
                        raise ValueError
                except (ValueError, KeyError, TypeError):
                    row.fail("보육자녀내역", "적격 자녀 ID·생일·배분액 JSON 필요; 중복/나이/합계 불일치")
                qualifies = True
            if eligible and not qualifies:
                row.fail("요건 확인", "요건 확인 Y와 상세 요건이 모순됨")
            eligible = eligible and qualifies
            expected_a01 = "N" if kind == "영12③" and eligible else "Y"
            if declared_a01 != expected_a01:
                row.fail("A01 포함", "법정 분류와 불일치; 비과세 자가운전분만 제외, 초과분 포함")
            for child_id, value in parts:
                key = (eid, kind, month, child_id)
                available = remaining.get(key, 200_000)
                used = min(value, available) if eligible else 0
                remaining[key] = available - used
                exempt += used
                allocations.append({"key": key, "amount": value, "limit": 200_000,
                                    "remaining_before": available, "exempt": used,
                                    "taxable": value - used})
        else:
            if declared_a01 != "Y":
                row.fail("A01 포함", "과세 지급액은 A01 포함")
            if any(row.get(f) for f in ("법적 근거", "요건 확인", "한도 유형", "한도 집계 키", "보육자녀내역")):
                row.fail("과세구분", "비과세 상세와 과세 구분이 모순됨")
        taxable = amount - exempt if code != "D01" else 0
        a01 = 0 if code == "D01" else amount - (exempt if kind == "영12③" else 0)
        result.append({"employee": eid, "code": code, "amount": amount, "taxable": taxable,
                       "exempt": exempt, "a01": a01, "kind": kind, "allocations": allocations,
                       "source": row, "insurance_pay_base": taxable})
    return result


MID_MONTH_HIRE_NOTE = "월 중 입사: 입력 금액 사용, 일할 계산 안 함; 4대보험은 입력(가입·고지액) 그대로"


def calculate_payroll(roster, payments, month, *, rounding=insurance.DEFAULT_ROUNDING):
    employee_rows, employee_file = read_rows(roster, EMPLOYEE_REQUIRED, EMPLOYEE_OPTIONAL)
    payment_rows, payment_file = read_rows(payments, PAYMENT_REQUIRED, PAYMENT_OPTIONAL)
    employees = validate_employees(employee_rows, month)
    normalized = normalize_payments(payment_rows, employees, month)
    ledger, evidence = [], []
    # No date within the early-month form applicability uncertainty is silently certified.
    form_unknown = {"U14 과거 월 서식 적용 미확인"} if month < "2026-06" else set()
    global_unknown = set(form_unknown)
    global_notes = set()
    for eid, employee in employees.items():
        lines = [p for p in normalized if p["employee"] == eid]
        row = employee["source"]
        if not lines or not any(p["code"].startswith("P") and p["amount"] > 0 for p in lines):
            row.fail("사번", "양수 지급 내역 없음; A01 대상 여부 자동 추정 불가")
        gross = sum(p["amount"] for p in lines if p["code"] != "D01")
        taxable = sum(p["taxable"] for p in lines)
        exempt = sum(p["exempt"] for p in lines)
        try:
            tax = calculate(taxable, employee["family"], employee["children"], employee["paid"], employee["ratio"])
        except CalculationError as exc:
            refs = ", ".join(f"{p['source'].file}:{p['source'].row}행" for p in lines)
            row.fail("조회 월급여액", f"{exc}; 지급 원자료={refs}")
        tax_detail = asdict(tax)
        ins, unknown, notes = {}, set(form_unknown), []
        insurance_month = employee["insurance_month"]
        health_pending = "U5" if rounding.health_unit != 10 else ""
        care_pending = "U5" if health_pending or rounding.care_unit != 10 else ""
        for kind, rule, pending in (("국민연금", "R3", ""), ("건강보험", "R4", health_pending),
                                     ("장기요양", "R5", care_pending), ("고용보험", "R6", "U7" if rounding.employment_unit != 10 else "")):
            active = employee["insured"]["건강보험" if kind == "장기요양" else kind]
            if active:
                if kind == "국민연금":
                    detail = insurance.pension(row.integer("국민연금 기준액"), insurance_month)
                elif kind == "건강보험":
                    detail = insurance.health(row.integer("건강보험 기준액"), rounding)
                elif kind == "장기요양":
                    detail = insurance.care(ins["건강보험"]["amount"], insurance_month, rounding)
                else:
                    detail = insurance.employment(sum(p["insurance_pay_base"] for p in lines), rounding)
            else:
                detail = {"base": 0, "before": Fraction(0), "after": 0, "effective": "2026-01-01"}
            notice = row.get(kind + " 고지액")
            amount = row.integer(kind + " 고지액") if notice != "" else detail["after"]
            origin = "고지액" if notice != "" else "계산" if active else "미가입"
            # U7 and experimental U5 overrides also affect notice comparisons.
            if pending and active:
                reason = "U7 비기본 고용보험 절사 단위 적용" if pending == "U7" else "U5 검증 범위 밖 절사 단위 적용"
                unknown.add(reason + (" (고지액 비교 계산)" if notice else ""))
            if kind == "고용보험" and active and not pending:
                notes.append(EMPLOYMENT_NOTE)
            detail.update({"rule": rule, "month": insurance_month, "origin": origin, "amount": amount,
                           "adjustment": amount - detail["after"], "unverified": pending if active else "",
                           "sources": SOURCES[rule], "source_row": row.ref(*row.values),
                           "decision_month": row.get(("건강보험" if kind == "장기요양" else kind) + " 적용월"),
                           "payment_sources": [p["source"].ref("금액") for p in lines] if kind == "고용보험" else []})
            ins[kind] = detail
        deductions = tax.income_tax + tax.local_income_tax + sum(i["amount"] for i in ins.values())
        other = -sum(p["amount"] for p in lines if p["code"] == "D01")
        deductions += other
        status = WARNING if unknown else DRAFT
        record = {"사번": eid, "성명": row.get("성명"), "부서": row.get("부서"),
                  **{code: sum(p["amount"] for p in lines if p["code"] == code) for code in CODES},
                  "지급액 계": gross, "과세 지급액": taxable, "비과세 지급액": exempt,
                  "조회 월급여액": taxable, "가족 수": employee["family"], "자녀 수": employee["children"],
                  "비율": employee["ratio"], "지급일": employee["paid"].isoformat(),
                  "소득세": tax.income_tax, "지방소득세": tax.local_income_tax}
        record["재직 비고"] = MID_MONTH_HIRE_NOTE if employee["mid_month_hire"] else ""
        # The table calculator's displayed tax can precede Article 86 non-collection.
        # Keep the amount columns as actual withholding; explain the zero separately.
        record["소득세 처리"] = (
            tax.guidance_note if tax.guidance_note else
            "간이세액 0원 (소액 부징수 전)" if tax.income_after_truncation == 0 else
            f"소액 부징수: {tax.income_after_truncation:,}원 → 0원" if tax.small_amount_non_collection else
            f"징수: {tax.income_tax:,}원")
        for kind, detail in ins.items():
            record.update({kind: detail["amount"], kind + " 기준액": detail["base"],
                           kind + " 보험월": insurance_month, kind + " 결정 적용월": detail["decision_month"],
                           kind + " 조정액": detail["adjustment"], kind + " 출처": detail["origin"]})
        record["참고 안내"] = "; ".join(notes)
        global_notes.update(notes)
        record.update({"기타공제액": other, "공제 계": deductions, "차인지급액": gross - deductions,
                       "A01 포함 지급액": sum(p["a01"] for p in lines), "검증 상태": status,
                       "미확인 규칙": "; ".join(sorted(unknown)), "규칙 버전": VERSION})
        ledger.append(record)
        global_unknown.update(unknown)
        evidence.append({"employee": eid, "source": row.ref(*row.values), "tax": tax_detail,
                         "tax_rule": "R1/R2/R8", "tax_month": month,
                         "tax_sources": [p["source"].ref(*p["source"].values) for p in lines],
                         "insurance": ins, "result": record,
                         "mid_month_hire": employee["mid_month_hire"],
                         "mid_month_hire_note": record["재직 비고"]})
    non_additive = {"가족 수", "자녀 수", "비율"}
    totals = {key: sum(r[key] for r in ledger) for key, value in ledger[0].items()
              if type(value) is int and key not in non_additive}
    if any(abs(value) > 999_999_999_999_999 for value in totals.values()):
        raise CalculationError("합계 금액: 엑셀 15자리 정밀도 한계 초과")
    a01 = {"귀속월": month, "코드": "A01", "④ 인원": len(ledger),
           "⑤ 총지급액": totals["A01 포함 지급액"], "⑥ 소득세 등": totals["소득세"]}
    local = {"귀속월": month, "참고 항목": "지방소득세 (A01 서식 칸 아님)", "금액": totals["지방소득세"]}
    normalized_export = [{**{k: v for k, v in p.items() if k != "source"},
                          "rule": "R7/R8/5장", "month": month,
                          "effective": ("2023-01-01" if p["kind"] == "법12③러" else "2026-01-01"
                                        if p["kind"] == "법12③머2)" else "문서상 2026 적용; 최초 시행일 미특정"),
                          "sources": SOURCES["R7"] + SOURCES["A01"],
                          "source": p["source"].ref(*p["source"].values),
                          "input": p["source"].values} for p in normalized]
    audit = {"version": VERSION, "month": month, "sources": [employee_file, payment_file],
             "rules": SOURCES, "rounding_policy": asdict(rounding),
             "employees": evidence, "normalized_payments": normalized_export,
             "normalized_employees": [{"source": r.ref(*r.values), "values": r.values} for r in employee_rows],
             "totals": totals, "a01": a01, "local_reference": local,
             "aggregation": "사원별 확정 금액의 정수 합계; 합계에 세율 재적용 없음",
             "a01_rule": "5장/S23/S24; 과세 및 식대·보육 포함, 자가운전 비과세분 제외",
             "unverified": sorted(global_unknown), "notes": sorted(global_notes), "draft": True}
    return PayrollResult(month, ledger, totals, a01, local, audit, normalized_export, sorted(global_unknown),
                         sorted(global_notes))
