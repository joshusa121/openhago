"""Strict, source-preserving input contract for docs/01 section 2.

Schema and supported enums are documented in docs/05-급여-입출력.md.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import io
from pathlib import Path
import re
from zipfile import BadZipFile

from .withholding import CalculationError


EMPLOYEE_REQUIRED = (
    "사번", "성명", "입사일", "고용형태", "거주자 여부", "주/종 근무지",
    "공제대상가족수", "공제대상자녀수", "지급일", "보험월",
    "국민연금 가입", "국민연금 납부예외", "건강보험 자격", "장기요양 가입 제외",
    "장기요양 경감", "고용보험 피보험", "실업급여 부과 대상", "예외사항",
)
EMPLOYEE_OPTIONAL = (
    "퇴사일", "부서", "원천징수비율", "신청 제출일", "적용 시작일",
    "국민연금 기준액", "국민연금 적용월", "건강보험 기준액", "건강보험 적용월",
    "국민연금 고지액", "건강보험 고지액", "장기요양 고지액", "고용보험 고지액",
    "지급계좌", "이메일",
)
PAYMENT_REQUIRED = (
    "사번", "귀속월", "지급항목코드", "항목명", "금액", "과세구분",
    "A01 포함", "예외사항", "현금 지급", "학자금 여부", "특수비과세 대상", "계산유형",
)
PAYMENT_OPTIONAL = (
    "법적 근거", "요건 확인", "한도 유형", "한도 집계 키", "적용기간",
    "국민연금 보수 포함", "건강보험 보수 포함", "고용보험 보수 포함",
    "식사 제공", "본인 차량", "직접 운전", "업무 이용", "실제 여비 대체", "사업체 규정",
    "보육자녀내역", "출근일수", "근로시간", "계산식", "단가", "표 조회 제외액",
)


@dataclass
class SourceRow:
    file: str
    sheet: str
    row: int
    values: dict
    columns: dict

    def fail(self, field, message):
        raise CalculationError(f"{self.file} [{self.sheet}] {self.row}행 {field}: {message}")

    def get(self, field):
        return self.values.get(field, "")

    def required(self, field):
        value = self.get(field)
        if value == "":
            self.fail(field, "필수 값 누락 (빈 칸은 0이 아님)")
        return value

    def choice(self, field, choices):
        value = self.required(field)
        if value not in choices:
            self.fail(field, f"허용 값: {', '.join(choices)}")
        return value

    def integer(self, field, minimum=0):
        value = self.required(field)
        if not re.fullmatch(r"-?(0|[1-9][0-9]*)", value):
            self.fail(field, "원 단위 정수 필요; 소수점·쉼표·통화기호 불가")
        # Check before int(): Python's digit guard must not erase the source location.
        if len(value.lstrip("-")) > 15:
            self.fail(field, "엑셀 정밀도 한계(15자리) 초과")
        number = int(value)
        if number < minimum:
            self.fail(field, f"{minimum} 이상이어야 함")
        # Exact numeric Excel output is supported only through 15 decimal digits.
        if abs(number) > 999_999_999_999_999:
            self.fail(field, "엑셀 정밀도 한계(15자리) 초과")
        return number

    def day(self, field):
        value = self.required(field)
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError
            return date.fromisoformat(value)
        except ValueError:
            self.fail(field, "YYYY-MM-DD 날짜 필요")

    def month(self, field, *, insurance_year=True):
        value = self.required(field)
        pattern = r"2026-(0[1-9]|1[0-2])" if insurance_year else r"[0-9]{4}-(0[1-9]|1[0-2])"
        if not re.fullmatch(pattern, value) or value.startswith("0000"):
            self.fail(field, "지원 보험/귀속월은 2026-MM; 결정 적용월은 유효한 YYYY-MM")
        return value

    def ref(self, *fields):
        return {"file": self.file, "sheet": self.sheet, "row": self.row,
                "cells": {f: f"{column_name(self.columns[f])}{self.row}" for f in fields if f in self.columns}}


def column_name(number):
    name = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        name = chr(65 + remainder) + name
    return name


def read_rows(path, required, optional):
    try:
        return _read_rows(path, required, optional)
    except CalculationError:
        raise
    # Both ElementTree.ParseError and optional lxml.XMLSyntaxError inherit SyntaxError.
    except (OSError, ValueError, csv.Error, BadZipFile, SyntaxError, KeyError, IndexError) as exc:
        raise CalculationError(f"{path}: 입력 파일을 읽을 수 없음: {exc}") from exc


def _read_rows(path, required, optional):
    """First worksheet only; reject formulas rather than trust stale cached values."""
    path = Path(path).resolve()
    rows = []
    sheet = "CSV"
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with io.StringIO(data.decode("utf-8-sig"), newline="") as stream:
            reader = csv.reader(stream, strict=True)
            while True:
                start = reader.line_num + 1
                try:
                    values = next(reader)
                except StopIteration:
                    break
                except csv.Error as exc:
                    raise CalculationError(f"{path} {start}행: 잘못된 CSV: {exc}") from exc
                rows.append((start, values))
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), data_only=False, read_only=True)
        try:
            ws = book.worksheets[0]
            sheet = ws.title
            for line, cells in enumerate(ws.iter_rows(), 1):
                values = []
                for cell in cells:
                    if cell.data_type in ("f", "e"):
                        raise CalculationError(f"{path} [{sheet}] {cell.coordinate}: 수식/오류 셀은 값으로 저장해야 함")
                    values.append(cell.value)
                rows.append((line, values))
        finally:
            book.close()
    elif suffix == ".xls":
        import xlrd
        try:
            book = xlrd.open_workbook(file_contents=data, on_demand=True)
        except xlrd.XLRDError as exc:
            raise CalculationError(f"{path}: 잘못된 XLS 파일: {exc}") from exc
        try:
            ws = book.sheet_by_index(0)
            sheet = ws.name
            for i in range(ws.nrows):
                values = []
                for cell in ws.row(i):
                    if cell.ctype == xlrd.XL_CELL_ERROR:
                        raise CalculationError(f"{path} [{sheet}] {i + 1}행: 오류 셀")
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, book.datemode)
                    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    values.append(value)
                rows.append((i + 1, values))
        finally:
            book.release_resources()
    else:
        raise CalculationError(f"{path}: CSV, XLSX, XLS만 지원")
    if not rows:
        raise CalculationError(f"{path} 1행: 빈 파일")
    header = rows[0][1]
    while header and header[-1] is None:
        header.pop()
    if any(not isinstance(h, str) or not h for h in header) or len(set(header)) != len(header):
        raise CalculationError(f"{path} 1행: 비어 있거나 중복된 머리글")
    missing = set(required) - set(header)
    unknown = set(header) - set(required) - set(optional)
    if missing or unknown:
        raise CalculationError(f"{path} 1행 머리글: 누락={sorted(missing)}, 미지원={sorted(unknown)}")
    result = []
    for line, values in rows[1:]:
        if all(v in (None, "") for v in values):
            continue
        if len(values) > len(header) and any(v not in (None, "") for v in values[len(header):]):
            raise CalculationError(f"{path} {line}행: 머리글 밖 값")
        values = values[:len(header)] + [None] * max(0, len(header) - len(values))
        normalized = {}
        for field, value in zip(header, values):
            if value is None:
                value = ""
            elif isinstance(value, datetime):
                if value.time().isoformat() != "00:00:00":
                    raise CalculationError(f"{path} {line}행 {field}: 시간이 있는 날짜 미지원")
                value = value.date().isoformat()
            elif isinstance(value, date):
                value = value.isoformat()
            elif isinstance(value, float) and value.is_integer():
                # Excel stores numbers as doubles; convert integers before arithmetic.
                value = str(int(value))
            else:
                value = str(value)
            # XML 1.0 cannot represent these characters in the required XLSX output.
            # Reject at the input cell, rather than failing after writing CSVs.
            if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value):
                raise CalculationError(f"{path} [{sheet}] {line}행 {field}: 엑셀에 저장할 수 없는 제어문자")
            normalized[field] = value
        result.append(SourceRow(str(path), sheet, line, normalized,
                                {h: i for i, h in enumerate(header, 1)}))
    if not result:
        raise CalculationError(f"{path} 2행: 데이터 없음")
    return result, {"file": str(path), "sha256": digest, "sheet": sheet}


def validate_employees(rows, month):
    if not re.fullmatch(r"2026-(0[1-9]|1[0-2])", month):
        raise CalculationError("귀속월: 2026-MM 필요")
    from calendar import monthrange
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    employees = {}
    for row in rows:
        eid = row.required("사번")
        if not re.fullmatch(r"[A-Za-z0-9]{1,20}", eid) or eid in employees:
            row.fail("사번", "영숫자 20자 이내, 중복 불가")
        if len(row.required("성명")) > 50:
            row.fail("성명", "50자 초과")
        for field, value in (("고용형태", "상용"), ("거주자 여부", "Y"), ("주/종 근무지", "주"),
                             ("예외사항", "없음"), ("국민연금 납부예외", "N"),
                             ("장기요양 가입 제외", "N"), ("장기요양 경감", "N")):
            if row.required(field) != value:
                row.fail(field, "지원하지 않는 예외 또는 확인 누락")
        joined = row.day("입사일")
        if joined > last:
            row.fail("입사일", "귀속월 말일 이후 입사(해당 월 미재직)는 범위 밖")
        if row.get("퇴사일"):
            departed = row.day("퇴사일")
            if departed < joined or departed <= last:
                row.fail("퇴사일", "퇴사월/미재직은 범위 밖; 미래 퇴사 예정일은 허용")
        paid = row.day("지급일")
        if not first <= paid <= last:
            row.fail("지급일", "지급월과 귀속월 불일치")
        family = row.integer("공제대상가족수", 1)
        children = row.integer("공제대상자녀수")
        if children >= family:
            row.fail("공제대상자녀수", "본인을 제외한 가족 수보다 많음")
        ratio = row.integer("원천징수비율") if row.get("원천징수비율") else 100
        if ratio not in (80, 100, 120):
            row.fail("원천징수비율", "80/100/120만 지원")
        dates_present = bool(row.get("신청 제출일") or row.get("적용 시작일"))
        if ratio != 100 or dates_present:
            submitted, start = row.day("신청 제출일"), row.day("적용 시작일")
            if not submitted <= start <= paid or start.year != paid.year:
                row.fail("적용 시작일", "제출일 이후·지급일 이전 및 해당 과세기간의 적용 필요")
        insurance_month = row.month("보험월")
        insured = {kind: row.choice(field, ("Y", "N")) == "Y" for kind, field in (
            ("국민연금", "국민연금 가입"), ("건강보험", "건강보험 자격"), ("고용보험", "고용보험 피보험"))}
        ei_subject = row.choice("실업급여 부과 대상", ("Y", "N")) == "Y"
        if insured["고용보험"] != ei_subject:
            row.fail("실업급여 부과 대상", "가입/부과 대상 불일치는 예외 명세 전 중단")
        for kind in ("국민연금", "건강보험"):
            if insured[kind]:
                row.integer(kind + " 기준액")
                if row.month(kind + " 적용월", insurance_year=False) > insurance_month:
                    row.fail(kind + " 적용월", "보험월에 아직 적용되지 않은 결정 기준액")
            elif row.get(kind + " 기준액") or row.get(kind + " 적용월"):
                row.fail(kind + " 기준액", "미가입자의 기준액/적용월 불일치")
        for kind in ("국민연금", "건강보험", "장기요양", "고용보험"):
            if row.get(kind + " 고지액"):
                notice = row.integer(kind + " 고지액")
                active = insured["건강보험" if kind == "장기요양" else kind]
                if not active and notice:
                    row.fail(kind + " 고지액", "미가입자에게 양수 고지액")
        employees[eid] = {"source": row, "family": family, "children": children,
                          "ratio": ratio, "paid": paid, "mid_month_hire": joined > first, "insurance_month": insurance_month,
                          "insured": insured}
    return employees
