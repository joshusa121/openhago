"""R3–R6, exact fractions. U7 payroll withholding rounding remains provisional."""
from dataclasses import dataclass
from fractions import Fraction

from .withholding import CalculationError


def floor_to(value, unit):
    value = Fraction(value)
    if value < 0:
        raise CalculationError("음수 보험 정산은 지원하지 않음")
    return value.numerator // (value.denominator * unit) * unit


@dataclass(frozen=True)
class ProvisionalRounding:
    """Rounding policy, retaining the original public name for compatibility.

    Default health/care stages are verified in docs/08 (U5).
    Non-default health/care units are experimental and must remain unverified.
    Employment withholding rounding (U7) is not certified by this policy.
    """
    health_unit: int = 10
    care_unit: int = 10
    employment_unit: int = 10

    def __post_init__(self):
        for unit in (self.health_unit, self.care_unit, self.employment_unit):
            if type(unit) is not int or unit < 1:
                raise ValueError("절사 단위는 양의 정수")


DEFAULT_ROUNDING = ProvisionalRounding()


def pension(base, month):
    lower, upper = (400_000, 6_370_000) if month < "2026-07" else (410_000, 6_590_000)
    thousands = floor_to(base, 1000)
    bounded = min(upper, max(lower, thousands))
    before = bounded * Fraction(475, 10000)
    return {"reported_base": base, "after_thousand_truncation": thousands,
            "lower": lower, "upper": upper, "base": bounded, "rate": Fraction(475, 10000),
            "before": before, "after": floor_to(before, 10), "unit": 10,
            "effective": "2026-01-01", "limit_effective": "2026-07-01" if month >= "2026-07" else "2026-01-01"}


def health(base, rounding=DEFAULT_ROUNDING):
    total = base * Fraction(719, 10000)
    bounded = min(Fraction(9_183_480), max(Fraction(20_160), total))
    before = bounded / 2
    return {"base": base, "rate": Fraction(719, 20000), "total_before_limits": total,
            "total_after_limits": bounded, "before": before,
            "after": floor_to(before, rounding.health_unit), "unit": rounding.health_unit,
            "effective": "2026-01-01"}


def care(health_amount, month, rounding=DEFAULT_ROUNDING):
    ratio = Fraction(9448, 71900) if month < "2026-11" else Fraction(1314, 10000)
    before = health_amount * ratio
    return {"base": health_amount, "rate": ratio, "before": before,
            "after": floor_to(before, rounding.care_unit), "unit": rounding.care_unit,
            "effective": "2026-01-01" if month < "2026-11" else "2026-11-27",
            "application": "보험월 2026-11부터 반올림 비율" if month >= "2026-11" else "원 비율 유지"}


def employment(paid_base, rounding=DEFAULT_ROUNDING):
    before = paid_base * Fraction(9, 1000)
    return {"base": paid_base, "rate": Fraction(9, 1000), "before": before,
            "after": floor_to(before, rounding.employment_unit), "unit": rounding.employment_unit,
            "effective": "2025-12-23", "basis": "징수법 시행령19: 지급 보수 (월 1회 정상 급여 범위)",
            "basis_verified": True, "rounding_verified": False}
