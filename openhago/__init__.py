"""OpenHago's first unit: monthly wage income and local income tax only."""
from .withholding import CalculationError, TaxResult, WithholdingTable, calculate

__all__ = ["CalculationError", "TaxResult", "WithholdingTable", "calculate"]
