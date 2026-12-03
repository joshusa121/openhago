"""입력 엑셀 양식(빈 양식 + 가상 예제)을 만든다. 배포본에 넣을 용도이며 저장소에는 결과물을 넣지 않는다.

python scripts/make_templates.py <대상 폴더>
머리글과 값은 examples/payroll의 CSV에서 가져온다(가상 예제만 사용).
"""
from __future__ import annotations

import csv
import re
import shutil
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "payroll"
INTEGER = re.compile(r"^-?\d+$")


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.reader(stream))


def cell(value):
    # 금액·인원 같은 정수는 숫자 칸으로, 날짜·월·사번은 글자 그대로 둔다(앞자리 0 보존).
    return int(value) if INTEGER.match(value) and not (len(value) > 1 and value.startswith("0")) else value


def write_book(path, rows, sheet):
    book = Workbook()
    sheet_obj = book.active
    sheet_obj.title = sheet
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            sheet_obj.cell(row=r, column=c, value=cell(value) if r > 1 else value)
    for c, header in enumerate(rows[0], 1):
        sheet_obj.cell(row=1, column=c).font = Font(bold=True)
        sheet_obj.column_dimensions[get_column_letter(c)].width = max(10, len(header) * 2 + 2)
    sheet_obj.freeze_panes = "A2"
    book.save(path)


def make_templates(dest):
    dest = Path(dest)
    (dest / "빈 양식").mkdir(parents=True, exist_ok=True)
    (dest / "가상 예제").mkdir(parents=True, exist_ok=True)
    for source, label in (("employees.csv", "사원명부"), ("payments.csv", "지급내역")):
        rows = read_csv(EXAMPLES / source)
        write_book(dest / "빈 양식" / f"{label}-빈양식.xlsx", rows[:1], label)
        write_book(dest / "가상 예제" / f"{label}-가상예제.xlsx", rows, label)
        shutil.copyfile(EXAMPLES / source, dest / "가상 예제" / f"{label}-가상예제.csv")
    return dest


if __name__ == "__main__":
    print(make_templates(sys.argv[1]))
