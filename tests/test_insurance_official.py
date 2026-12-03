"""Official calculator observations on 2026-12-01; see docs/08 for limitations.

Frozen outputs are independent of application arithmetic. Calculator observations
do not certify payroll employment rounding or override the November care law.
"""
from fractions import Fraction

import pytest

from openhago.insurance import care, employment, floor_to, health


# 4insure UI observations; employment also checked in the COMWEL calculator.
@pytest.mark.parametrize("base,health_observed,care_observed,employment_observed", [
    (2_000_496, 71_910, 9_440, 18_000),
    (2_002_652, 71_990, 9_450, 18_020),
    (2_002_752, 71_990, 9_450, 18_020),
    (2_006_917, 72_140, 9_470, 18_060),
    (2_013_212, 72_370, 9_500, 18_110),
])
def test_official_stage_boundaries(base, health_observed, care_observed, employment_observed):
    assert health(base)["after"] == health_observed
    assert care(health_observed, "2026-10")["after"] == care_observed
    assert care(health_observed, "2026-11")["after"] == care_observed
    # Each selected boundary rejects an untruncated health base for care.
    for ratio in (Fraction(9448, 71900), Fraction(1314, 10000)):
        assert floor_to(Fraction(base * 719, 20000) * ratio, 10) == care_observed + 10
    assert employment(base)["after"] == employment_observed
    assert employment(base)["basis_verified"] is True
    assert employment(base)["rounding_verified"] is False
    assert floor_to(Fraction(base * 9, 1000), 1) != employment_observed


@pytest.mark.parametrize("base,health_observed,calculator_old,november_legal", [
    (2_004_800, 72_070, 9_470, 9_460),
    (2_009_000, 72_220, 9_490, 9_480),
    (2_015_300, 72_450, 9_520, 9_510),
    (2_025_900, 72_830, 9_570, 9_560),
    (2_036_500, 73_210, 9_620, 9_610),
])
def test_november_law_takes_precedence_over_stale_calculator(
        base, health_observed, calculator_old, november_legal):
    assert health(base)["after"] == health_observed
    assert care(health_observed, "2026-10")["after"] == calculator_old
    assert care(health_observed, "2026-11")["after"] == november_legal
    assert care(health_observed, "2026-12")["after"] == november_legal


@pytest.mark.parametrize("base", [2_000_496, 2_002_652, 2_002_752, 2_006_917, 2_013_212])
def test_total_truncation_cannot_be_distinguished_if_share_is_truncated_again(base):
    total = Fraction(base * 719, 10000)
    assert floor_to(floor_to(total, 10) / Fraction(2), 10) == floor_to(total / 2, 10)


@pytest.mark.parametrize("base,health_observed,care_observed,total_first_candidate", [
    (2_002_643, 71_990, 9_450, 9_460),
    (2_006_816, 72_140, 9_470, 9_480),
    (2_013_213, 72_370, 9_500, 9_510),
    (2_017_386, 72_520, 9_520, 9_530),
    (2_019_611, 72_600, 9_530, 9_540),
])
def test_care_does_not_connect_the_separately_truncated_total_health_premium(
        base, health_observed, care_observed, total_first_candidate):
    assert health(base)["after"] == health_observed
    assert care(health_observed, "2026-10")["after"] == care_observed
    total_health = floor_to(Fraction(base * 719, 10000), 10)
    assert floor_to(total_health * Fraction(9448, 71900) / 2, 10) == total_first_candidate
