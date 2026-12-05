"""Official Hometax low-wage guidance, without inventing Annex 2 rows."""
from dataclasses import replace

import pytest

from openhago import CalculationError, calculate
from openhago.withholding import LOW_WAGE_SOURCE, WithholdingTable


@pytest.mark.parametrize("day", ["2026-01-01", "2026-02-28", "2026-03-01", "2026-12-31"])
@pytest.mark.parametrize("wage", [0, 1, 600000, 700000, 769999])
@pytest.mark.parametrize("ratio,family,children", [(80, 1, 0), (100, 2, 1), (120, 12, 3)])
def test_guidance_zero_for_supported_dates_and_valid_families(day, wage, ratio, family, children):
    result = calculate(wage, family, children, day, ratio)
    assert (result.table_tax, result.after_child_deduction, result.after_ratio,
            result.income_after_truncation, result.income_tax, result.local_income_tax) == (0,) * 6
    assert result.source_url == LOW_WAGE_SOURCE
    assert result.table_csv_row is result.table_interval is None
    assert result.family_taxes == () and result.formula_interval is None
    assert result.guidance_note and result.table_sha256


@pytest.mark.parametrize("wage,expected", [(770000, (0, 0, 0)), (1059999, (0, 0, 0)),
                                          (1060000, (0, 1040, 1240))])
def test_guidance_does_not_replace_existing_table_or_non_collection(wage, expected):
    for ratio, income in zip((80, 100, 120), expected):
        result = calculate(wage, 1, 0, "2026-03-01", ratio)
        assert result.income_tax == income
        assert result.table_csv_row is not None and result.table_interval is not None
        assert len(result.family_taxes) == 11 and result.guidance_note is None
        assert result.source_url != LOW_WAGE_SOURCE


@pytest.mark.parametrize("wage,family,children,day,ratio", [
    (-1, 1, 0, "2026-03-01", 100), (1.0, 1, 0, "2026-03-01", 100),
    (True, 1, 0, "2026-03-01", 100), (700000, 0, 0, "2026-03-01", 100),
    (700000, 1, 1, "2026-03-01", 100), (700000, 1, 0, "2026-03-01", 90),
    (700000, 1, 0, "2025-12-31", 100), (700000, 1, 0, "2027-01-01", 100),
])
def test_low_wage_does_not_skip_input_or_date_validation(wage, family, children, day, ratio):
    with pytest.raises(CalculationError):
        calculate(wage, family, children, day, ratio)


def test_guidance_does_not_mask_missing_first_table_row():
    table = WithholdingTable()
    table._versions = tuple(replace(v, rows=v.rows[1:], lower_bounds=v.lower_bounds[1:])
                            for v in table._versions)
    with pytest.raises(CalculationError, match="outside the verified table range"):
        table.calculate(769999, 1, 0, "2026-03-01")
