"""사무소 직원용 창의 실행부와 오류 안내. 계산은 명령줄과 같은 함수를 쓴다."""
import shutil
import sys
import time
from pathlib import Path

import pytest

from openhago import gui
from openhago.__main__ import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
EMP = ROOT / "examples/payroll/employees.csv"
PAY = ROOT / "examples/payroll/payments.csv"


def folders(path):
    return sorted(p for p in Path(path).iterdir() if p.is_dir())


def test_gui_matches_cli(tmp_path, capsys):
    outcome = gui.run_payroll(EMP, PAY, "2026-11", "주식회사 가상예제", tmp_path / "gui")
    assert cli_main(["--employees", str(EMP), "--payments", str(PAY), "--month", "2026-11",
                     "--workplace", gui.workplace_id("주식회사 가상예제"), "--workplace-name", "주식회사 가상예제",
                     "--output", str(tmp_path / "cli")]) == 0
    a, b = outcome.path, folders(tmp_path / "cli")[0]
    assert a.name == b.name
    for csv in sorted(a.glob("*.csv")):
        assert csv.read_bytes() == (b / csv.name).read_bytes(), csv.name
    assert len(list(a.glob("*_급여명세서.pdf"))) == 5
    assert outcome.summary[0].startswith("A01 ④ 5명 / ⑤ 15499002원 / ⑥ 239080원")
    assert outcome.path.is_dir()


def test_workplace_id_is_stable_and_safe():
    assert gui.workplace_id("주식회사 가상예제") == gui.workplace_id("  주식회사 가상예제 ")
    assert gui.workplace_id("가") != gui.workplace_id("나")
    assert gui.workplace_id("가").startswith("w-") and gui.workplace_id("가").isascii()


@pytest.mark.parametrize("args, text", [
    (("", PAY, "2026-11", "x"), "사원 명부"),
    ((EMP, "", "2026-11", "x"), "지급 내역"),
    ((EMP, PAY, "2026-13", "x"), "귀속월"),
    ((EMP, PAY, "202611", "x"), "귀속월"),
    ((EMP, PAY, "2026-11", "  "), "사업장 이름"),
    (("없는파일.csv", PAY, "2026-11", "x"), "찾을 수 없습니다"),
    ((ROOT / "README.md", PAY, "2026-11", "x"), "엑셀"),
])
def test_input_problems_are_korean_and_specific(args, text, tmp_path):
    with pytest.raises(gui.InputProblem) as info:
        gui.run_payroll(*args, tmp_path)
    assert text in gui.friendly(info.value)


def test_calculation_error_is_explained(tmp_path):
    bad = tmp_path / "bad.csv"
    shutil.copy(PAY, bad)
    bad.write_text(bad.read_text(encoding="utf-8").replace("S001", "S999", 1), encoding="utf-8")
    with pytest.raises(Exception) as info:
        gui.run_payroll(EMP, bad, "2026-11", "x", tmp_path / "o")
    message = gui.friendly(info.value)
    assert "계산을 멈췄습니다" in message and "2행 사번" in message and "bad.csv" in message
    assert not (tmp_path / "o").exists() or not any(p.is_dir() and not p.name.startswith(".") for p in (tmp_path / "o").iterdir())


def test_permission_and_missing_messages():
    assert "엑셀에서 그 파일이 열려 있으면" in gui.friendly(PermissionError("x"))
    assert "찾을 수 없습니다" in gui.friendly(FileNotFoundError("x"))
    assert "예상하지 못한 오류" in gui.friendly(RuntimeError("x"))


def test_previous_month():
    from datetime import date
    assert gui.previous_month(date(2026, 12, 3)) == "2026-11"
    assert gui.previous_month(date(2027, 1, 15)) == "2026-12"


def test_window_runs_example(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = gui.build_window(tk.Tk())
    except tk.TclError:
        pytest.skip("화면을 열 수 없는 환경")
    try:
        opened = []
        monkeypatch.setattr(gui, "open_folder", opened.append)
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        buttons = {w.cget("text"): w for w in widgets(root) if w.winfo_class() == "TButton"}
        assert buttons["결과 폴더 열기"].instate(["disabled"])
        v = root.openhago_variables
        for key, value in (("employees", EMP), ("payments", PAY), ("name", "주식회사 가상예제"),
                           ("month", "2026-11"), ("output", tmp_path / "w")):
            v[key].set(str(value))
        buttons["계산 실행"].invoke()
        deadline = time.time() + 60
        while root.openhago_state["busy"] and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        root.update()
        assert root.openhago_state["result"] is not None
        assert root.openhago_state["result"].is_dir()
        assert buttons["결과 폴더 열기"].instate(["!disabled"])
        buttons["결과 폴더 열기"].invoke()
        assert opened == [root.openhago_state["result"]]
    finally:
        root.destroy()
