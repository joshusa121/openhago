"""사무소 직원용 간단한 창. 계산은 명령줄과 같은 함수를 그대로 부른다.

python -m openhago.gui  (배포본: OpenHago.exe)
네트워크를 쓰지 않는다. 입력 파일을 읽고 결과 폴더에만 쓴다.
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .payroll import calculate_payroll
from .payroll_output import export_payroll
from .tool_results import default_output
from .withholding import CalculationError

MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class InputProblem(Exception):
    """창에 그대로 보여줄 한국어 안내."""


@dataclass
class Outcome:
    path: Path
    status: str
    summary: list


def workplace_id(name: str) -> str:
    """사업장 이름에서 폴더·이력용 고정 식별자를 만든다(같은 이름 → 같은 식별자)."""
    clean = unicodedata.normalize("NFC", name).strip()
    return "w-" + hashlib.sha256(clean.encode("utf-8")).hexdigest()[:10]


def friendly(exc: BaseException) -> str:
    if isinstance(exc, InputProblem):
        return str(exc)
    if isinstance(exc, PermissionError):
        return ("파일이나 폴더를 열 수 없습니다. 엑셀에서 그 파일이 열려 있으면 닫고 다시 실행하세요. "
                "결과 폴더는 쓸 수 있는 곳이어야 합니다.\n(" + str(exc) + ")")
    if isinstance(exc, FileNotFoundError):
        return "파일이나 폴더를 찾을 수 없습니다. 선택한 위치가 맞는지 확인하세요.\n(" + str(exc) + ")"
    if isinstance(exc, CalculationError):
        return "계산을 멈췄습니다. 아래 내용을 확인해 입력 파일을 고친 뒤 다시 실행하세요.\n" + str(exc)
    if isinstance(exc, (OSError, ValueError)):
        return "입력 파일을 읽거나 결과를 저장하지 못했습니다.\n" + str(exc)
    return "예상하지 못한 오류가 났습니다. 입력 파일과 선택한 항목을 확인하고, 계속되면 아래 내용을 알려 주세요.\n" \
           + f"{type(exc).__name__}: {exc}"


def run_payroll(employees, payments, month, workplace_name, output=None) -> Outcome:
    """명령줄 `python -m openhago`와 같은 계산·저장. 문제는 InputProblem 또는 예외로 알린다."""
    employees, payments = (str(employees or "").strip(), str(payments or "").strip())
    month, name = (str(month or "").strip(), str(workplace_name or "").strip())
    if not employees:
        raise InputProblem("사원 명부 파일을 고르세요.")
    if not payments:
        raise InputProblem("지급 내역 파일을 고르세요.")
    for label, value in (("사원 명부", employees), ("지급 내역", payments)):
        if not Path(value).is_file():
            raise InputProblem(f"{label} 파일을 찾을 수 없습니다: {value}")
        if Path(value).suffix.lower() not in (".csv", ".xlsx", ".xls"):
            raise InputProblem(f"{label}는 엑셀(.xlsx, .xls) 또는 CSV 파일이어야 합니다: {Path(value).name}")
    if not MONTH.match(month):
        raise InputProblem("귀속월은 2026-11처럼 연-월 형식으로 쓰세요.")
    if not name:
        raise InputProblem("사업장 이름을 쓰세요. 급여명세서에 표시됩니다.")
    out = str(output).strip() if output else ""
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
    result = calculate_payroll(employees, payments, month)
    path = export_payroll(result, out or None, workplace=workplace_id(name), workplace_name=name)
    generated = len(list(Path(path).glob("*_급여명세서.pdf")))
    summary = [
        f"A01 ④ {result.a01['④ 인원']}명 / ⑤ {result.a01['⑤ 총지급액']}원 / ⑥ {result.a01['⑥ 소득세 등']}원",
        f"명세서 생성 {generated}명 / 미생성 {len(result.ledger) - generated}명 (명세서목록에서 사유 확인)",
    ]
    return Outcome(Path(path), result.status, summary)


def open_folder(path):
    os.startfile(str(path))  # Windows 전용. 다른 OS에서는 호출하지 않는다.


def previous_month(today=None):
    today = today or date.today()
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{year:04d}-{month:02d}"


def build_window(root=None):
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = root or tk.Tk()
    root.title("OpenHago 월 급여 계산")
    root.minsize(640, 520)
    frame = ttk.Frame(root, padding=14)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)
    variables = {key: tk.StringVar() for key in ("employees", "payments", "month", "name", "output")}
    variables["month"].set(previous_month())
    state = {"result": None, "busy": False}

    def pick_file(key):
        chosen = filedialog.askopenfilename(
            title="파일 선택", filetypes=[("엑셀 또는 CSV", "*.xlsx *.xls *.csv"), ("모든 파일", "*.*")])
        if chosen:
            variables[key].set(chosen)

    def pick_folder():
        chosen = filedialog.askdirectory(title="결과 폴더 선택")
        if chosen:
            variables["output"].set(chosen)

    rows = [("1. 사원 명부", "employees", True), ("2. 지급 내역", "payments", True)]
    for index, (label, key, is_file) in enumerate(rows):
        ttk.Label(frame, text=label).grid(row=index, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=variables[key]).grid(row=index, column=1, sticky="ew", padx=6)
        ttk.Button(frame, text="찾기", command=lambda k=key: pick_file(k)).grid(row=index, column=2)
    ttk.Label(frame, text="3. 귀속월 (예: 2026-11)").grid(row=2, column=0, sticky="w", pady=4)
    ttk.Entry(frame, textvariable=variables["month"], width=12).grid(row=2, column=1, sticky="w", padx=6)
    ttk.Label(frame, text="4. 사업장 이름").grid(row=3, column=0, sticky="w", pady=4)
    ttk.Entry(frame, textvariable=variables["name"]).grid(row=3, column=1, sticky="ew", padx=6)
    ttk.Label(frame, text="5. 결과 폴더").grid(row=4, column=0, sticky="w", pady=4)
    ttk.Entry(frame, textvariable=variables["output"]).grid(row=4, column=1, sticky="ew", padx=6)
    ttk.Button(frame, text="찾기", command=pick_folder).grid(row=4, column=2)
    try:
        hint = f"비워 두면 {default_output()} 에 저장합니다."
    except CalculationError:
        hint = "이 컴퓨터에서는 결과 폴더를 직접 골라야 합니다."
    ttk.Label(frame, text=hint, foreground="#555").grid(row=5, column=1, columnspan=2, sticky="w", padx=6)

    buttons = ttk.Frame(frame)
    buttons.grid(row=6, column=0, columnspan=3, sticky="w", pady=10)
    run_button = ttk.Button(buttons, text="계산 실행")
    run_button.pack(side="left")
    open_button = ttk.Button(buttons, text="결과 폴더 열기", state="disabled")
    open_button.pack(side="left", padx=8)

    message = tk.Text(frame, height=14, wrap="word", state="disabled")
    message.grid(row=7, column=0, columnspan=3, sticky="nsew")
    frame.rowconfigure(7, weight=1)

    def show(text):
        message.configure(state="normal")
        message.delete("1.0", "end")
        message.insert("1.0", text)
        message.configure(state="disabled")

    def finished(outcome, error):
        state["busy"] = False
        run_button.configure(state="normal")
        if error is not None:
            show("[실패]\n" + friendly(error))
            return
        state["result"] = outcome.path
        open_button.configure(state="normal")
        show("[완료]\n" + outcome.status + "\n" + "\n".join(outcome.summary) + f"\n\n결과 폴더:\n{outcome.path}\n\n"
             "이 결과는 초안입니다. 상태에 '미확인'이 있으면 신고에 쓰지 마세요.")

    def start():
        if state["busy"]:
            return
        state["busy"] = True
        run_button.configure(state="disabled")
        open_button.configure(state="disabled")
        show("계산 중입니다…")
        args = [variables[k].get() for k in ("employees", "payments", "month", "name", "output")]

        box = {}

        def work():
            try:
                box["done"] = (run_payroll(*args), None)
            except BaseException as exc:  # 창이 멈추지 않도록 모두 안내문으로 바꾼다
                box["done"] = (None, exc)

        def poll():  # 창 갱신은 항상 주 스레드에서 한다
            if "done" in box:
                finished(*box["done"])
            else:
                root.after(100, poll)

        threading.Thread(target=work, daemon=True).start()
        root.after(100, poll)

    run_button.configure(command=start)
    open_button.configure(command=lambda: state["result"] and open_folder(state["result"]))
    root.openhago_state = state
    root.openhago_variables = variables
    root.openhago_start = start
    return root


def main():
    build_window().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
