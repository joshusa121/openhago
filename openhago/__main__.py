"""python -m openhago --employees ... --payments ... --month ... [--output ...]"""
import argparse
import sys

from .payroll import calculate_payroll
from .payroll_output import export_payroll
from .withholding import CalculationError


def main(argv=None):
    parser = argparse.ArgumentParser(description="월 급여 → 급여대장 → A01 금액표 (초안)")
    parser.add_argument("--employees", required=True, help="사원 명부 CSV/XLSX/XLS")
    parser.add_argument("--payments", required=True, help="월 지급 내역 CSV/XLSX/XLS")
    parser.add_argument("--month", required=True, help="귀속월 YYYY-MM")
    parser.add_argument("--output", help="결과 판 보존 폴더 (기본: %%LOCALAPPDATA%%\\OpenHago\\payroll)")
    parser.add_argument("--workplace", default="default", help="사업장 고유 식별자 (소문자 영숫자/_/-, 기본 default)")
    parser.add_argument("--workplace-name", help="근로자에게 표시할 사업장 이름 (누락 시 명세서 미생성)")
    args = parser.parse_args(argv)
    try:
        result = calculate_payroll(args.employees, args.payments, args.month)
        path = export_payroll(result, args.output, workplace=args.workplace, workplace_name=args.workplace_name)
    except (CalculationError, OSError, ValueError) as exc:
        print(f"계산 중단: {exc}", file=sys.stderr)
        return 2
    print(f"{result.status}\n{path}")
    print(f"A01 ④ {result.a01['④ 인원']}명 / ⑤ {result.a01['⑤ 총지급액']}원 / ⑥ {result.a01['⑥ 소득세 등']}원")
    generated = len(list(path.glob("*_급여명세서.pdf")))
    print(f"명세서 생성 {generated}명 / 미생성 {len(result.ledger) - generated}명 (명세서목록에서 사유 확인)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
