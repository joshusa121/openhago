"""Requirements docs/01 R0–R2. Runtime dependencies: Python standard library only."""
from __future__ import annotations

from bisect import bisect_right
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from functools import lru_cache
import hashlib
from pathlib import Path
import re

DEFAULT_DATA = Path(__file__).resolve().parents[1] / "data" / "withholding"
LOW_WAGE_SOURCE = "https://teht.hometax.go.kr/ui/sf/a/a/UTESFAAF99.xml"
LOW_WAGE_NOTE = "홈택스 저급여 안내: 소득세 0원 (표 미수록 구간)"


class CalculationError(ValueError):
    """Input or evidence is unsupported; no estimated/partial tax is returned."""


def _integer(value, label: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise CalculationError(f"{label} must be an integer >= {minimum} (no floats/bools)")
    return value


def _csv_int(value: str) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]*", value):
        raise CalculationError(f"Invalid data integer: {value!r}")
    return int(value)


def _day(value) -> date:
    if type(value) is date:
        return value
    if type(value) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise CalculationError("withholding_date must be a date or YYYY-MM-DD string")


def _floor10(amount: Fraction) -> int:
    if amount < 0:
        raise CalculationError("Negative settlement is outside scope")
    return (amount.numerator // (amount.denominator * 10)) * 10


@dataclass(frozen=True)
class TaxResult:
    monthly_wage: int
    family_count: int
    child_count: int
    ratio: int
    withholding_date: date
    version: str
    source_url: str
    table_sha256: str
    table_csv_row: int | None  # None for official guidance outside the printed table.
    table_interval: tuple[int, int] | None  # [lower, upper); None for guidance.
    family_taxes: tuple[int, ...]  # Original 11 cells; empty when no table row is used.
    formula_interval: tuple[int, int | None] | None  # (lower, upper], None = unlimited.
    formula_sentence: str | None
    formula_addition: int
    formula_coefficient: Fraction
    family_adjustment: Fraction
    table_tax: Fraction  # T before child deduction; official guidance supplies zero below the table.
    child_deduction: int
    after_child_deduction: Fraction  # max(0, T-C)
    after_ratio: Fraction  # Also income tax before truncation.
    income_after_truncation: int  # I0, before small-amount non-collection.
    small_amount_non_collection: bool  # I0 < 1000, including zero.
    income_tax: int
    local_before_truncation: Fraction
    local_income_tax: int
    guidance_note: str | None = None


@dataclass(frozen=True)
class _Row:
    lower: int
    upper: int
    taxes: tuple[int, ...]
    csv_line: int


@dataclass(frozen=True)
class _Formula:
    lower: int
    upper: int | None
    addition: int
    coefficient: Fraction
    sentence: str


@dataclass(frozen=True)
class _Version:
    id: str
    start: date
    end: date | None
    source_url: str
    children: tuple[int, int, int]
    rows: tuple[_Row, ...]
    lower_bounds: tuple[int, ...]
    formulas: tuple[_Formula, ...]


def _read_csv(path: Path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class WithholdingTable:
    """Load and validate a complete, verified dataset; missing ranges fail closed.

    Below 770,000 won, explicit official Hometax guidance supplies zero without
    extending the printed table. Other missing table ranges still fail closed.
    This implementation supports withholding dates in 2026 only. An open-ended
    current-version CSV record does not certify the rules for future tax years.
    """

    def __init__(self, data_dir: str | Path = DEFAULT_DATA):
        folder = Path(data_dir)
        try:
            table_path = folder / "table.csv"
            self.table_sha256 = hashlib.sha256(table_path.read_bytes()).hexdigest()
            table = _read_csv(table_path)
            formulas = _read_csv(folder / "formulas.csv")
            metadata = _read_csv(folder / "versions.csv")
            versions = []
            known = {m["판 번호"] for m in metadata}
            if not known or len(known) != len(metadata):
                raise CalculationError("Missing or duplicate versions")
            if any(r["판 번호"] not in known for r in table + formulas):
                raise CalculationError("Data references an unknown version")
            for m in metadata:
                version = m["판 번호"]
                if m["표 본문 SHA-256"] != self.table_sha256:
                    raise CalculationError("Table SHA-256 does not match version metadata")
                rows = tuple(_Row(_csv_int(r["구간 하한"]), _csv_int(r["구간 상한"]),
                                  tuple(_csv_int(r[f"가족 {i}명"]) for i in range(1, 12)), line)
                             for line, r in enumerate(table, 2) if r["판 번호"] == version)
                if not rows or len(rows) != _csv_int(m["표 본문 행 수"]):
                    raise CalculationError("Missing table rows")
                if any(r.lower >= r.upper for r in rows) or any(
                    a.upper != b.lower for a, b in zip(rows, rows[1:])
                ):
                    raise CalculationError("Table has gaps, overlaps, or invalid intervals")
                if (rows[-1].lower, rows[-1].upper) != (10_000_000, 10_000_001):
                    raise CalculationError("Missing exact 10,000,000 won anchor")
                high, family = [], []
                for f in formulas:
                    if f["판 번호"] != version:
                        continue
                    if not f["구간 하한"]:
                        family.append(f)
                        continue
                    coefficient = Fraction(1)
                    for factor in f["계수"].split("*"):
                        if not re.fullmatch(r"0\.\d+", factor):
                            raise CalculationError("Invalid formula coefficient")
                        coefficient *= Fraction(factor)
                    high.append(_Formula(_csv_int(f["구간 하한"]),
                                         _csv_int(f["구간 상한"]) if f["구간 상한"] else None,
                                         _csv_int(f["가산액"]), coefficient, f["원본 산식 문장"]))
                if len(family) != 1 or (family[0]["구간 상한"], family[0]["가산액"], family[0]["계수"]) != ("", "0", "-1"):
                    raise CalculationError("Missing/unsupported family >11 formula")
                if len(high) != 6 or high[0].lower != 10_000_000 or high[-1].upper is not None:
                    raise CalculationError("Incomplete high-income formulas")
                if any(a.upper != b.lower for a, b in zip(high, high[1:])) or any(
                    f.upper is not None and f.lower >= f.upper for f in high
                ):
                    raise CalculationError("Formula gap/overlap")
                start = _day(m["원천징수 적용 시작일"])
                end = _day(m["원천징수 적용 종료일"]) if m["원천징수 적용 종료일"] else None
                if end is not None and end < start:
                    raise CalculationError("Invalid version dates")
                versions.append(_Version(version, start, end, m["출처 URL"],
                                         tuple(_csv_int(m[key]) for key in (
                                             "자녀 차감액 1명", "자녀 차감액 2명", "3명 이상 1명당 추가액")),
                                         rows, tuple(r.lower for r in rows), tuple(high)))
            versions.sort(key=lambda v: v.start)
            if any(a.end is None or a.end >= b.start for a, b in zip(versions, versions[1:])):
                raise CalculationError("Version validity overlaps")
            self._versions = tuple(versions)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, CalculationError):
                raise
            raise CalculationError(f"Cannot load verified withholding data: {exc}") from exc

    def calculate(self, monthly_wage: int, family_count: int, child_count: int,
                  withholding_date: date | str, ratio: int = 100) -> TaxResult:
        wage = _integer(monthly_wage, "monthly_wage")
        n = _integer(family_count, "family_count", 1)
        children = _integer(child_count, "child_count")
        _integer(ratio, "ratio")
        if ratio not in (80, 100, 120):
            raise CalculationError("ratio must be 80, 100 or 120")
        if children >= n:
            raise CalculationError("Children must fit in family_count excluding the employee")
        day = _day(withholding_date)
        if day.year != 2026:
            raise CalculationError("Withholding dates outside 2026 are unverified")
        candidates = [v for v in self._versions if v.start <= day and (v.end is None or day <= v.end)]
        if len(candidates) != 1:
            raise CalculationError("No unique verified version for withholding_date")
        v = candidates[0]
        high = None
        # Hometax's official inquiry handler explicitly says no withholding below
        # 1,060,000 won (docs/15). Use it only for the absent 0..769,999 range;
        # preserve every original table row and fail closed on other missing data.
        low_wage = wage < 770_000 and v.rows[0].lower == 770_000
        if low_wage:
            row = None
        elif wage > 10_000_000:
            high = next((f for f in v.formulas if f.lower < wage and (f.upper is None or wage <= f.upper)), None)
            if high is None:
                raise CalculationError("No verified formula for this wage")
            row = v.rows[-1]
        else:
            index = bisect_right(v.lower_bounds, wage) - 1
            if index < 0 or not v.rows[index].lower <= wage < v.rows[index].upper:
                raise CalculationError("Wage is outside the verified table range")
            row = v.rows[index]
        addition = Fraction(high.addition) + (wage - high.lower) * high.coefficient if high else Fraction(0)
        family_adjustment = Fraction((row.taxes[9] - row.taxes[10]) * max(0, n - 11)) if row else Fraction(0)
        # The common high-income addition cancels in T10-family minus T11-family.
        table_tax = Fraction(row.taxes[min(n, 11) - 1]) + addition - family_adjustment if row else Fraction(0)
        child_deduction = (0 if children == 0 else v.children[0] if children == 1
                           else v.children[1] + max(0, children - 2) * v.children[2])
        after_child = max(Fraction(0), table_tax - child_deduction)
        after_ratio = after_child * Fraction(ratio, 100)
        truncated = _floor10(after_ratio)
        small = truncated < 1000
        income = 0 if small else truncated
        local_before = Fraction(income, 10)
        return TaxResult(
            wage, n, children, ratio, day, v.id, LOW_WAGE_SOURCE if low_wage else v.source_url, self.table_sha256,
            row.csv_line if row else None, (row.lower, row.upper) if row else None, row.taxes if row else (),
            (high.lower, high.upper) if high else None, high.sentence if high else None,
            high.addition if high else 0, high.coefficient if high else Fraction(0),
            family_adjustment, table_tax, child_deduction, after_child, after_ratio,
            truncated, small, income, local_before, _floor10(local_before),
            LOW_WAGE_NOTE if low_wage else None,
        )


@lru_cache(maxsize=1)
def _default_table() -> WithholdingTable:
    return WithholdingTable()


def calculate(monthly_wage: int, family_count: int, child_count: int,
              withholding_date: date | str, ratio: int = 100) -> TaxResult:
    """Calculate a normal resident employee's monthly taxes with the bundled data.

    monthly_wage is the integer won wage already excluding non-taxable amounts;
    it must not have insurance or other payroll deductions subtracted. Scholarships,
    bonuses, relief and other exceptions are outside this API's supported input.
    """
    return _default_table().calculate(monthly_wage, family_count, child_count, withholding_date, ratio)
