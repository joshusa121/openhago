from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from openhago.__main__ import main
from openhago.payroll import DRAFT
from openhago.payroll_output import export_payroll
import openhago.tool_results as tool_results
from test_payroll import EXAMPLES, ROOT, inputs, one_employee, run


@pytest.fixture
def inbox():
    path = Path(os.environ["LOCALAPPDATA"]) / "TaxOS" / "tool-results"
    path.mkdir(parents=True)
    return path


def records(inbox):
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(inbox.glob("*.json"))]


def command(*extra):
    return ["--employees", str(EXAMPLES / "employees.csv"),
            "--payments", str(EXAMPLES / "payments.csv"), "--month", "2026-11",
            "--workplace", "0001234567", "--workplace-name", "주식회사 가상예제", *extra]


def test_cli_default_root_revisions_and_immutable_taxos_records(inbox):
    before = datetime.now().replace(microsecond=0)
    first = subprocess.run([sys.executable, "-m", "openhago", *command()], cwd=ROOT,
                           capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert first.returncode == 0, first.stderr
    assert first.stderr == ""
    saved = {p.name: p.read_bytes() for p in inbox.iterdir()}
    second = subprocess.run([sys.executable, "-m", "openhago", *command()], cwd=ROOT,
                            capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert second.returncode == 0, second.stderr
    root = Path(os.environ["LOCALAPPDATA"]) / "OpenHago" / "payroll"
    folders = sorted(root.iterdir())
    assert [f.name for f in folders] == [f"0001234567_2026-11_r{n:06d}_{DRAFT}" for n in (1, 2)]
    assert str(folders[0]) in first.stdout and str(folders[1]) in second.stdout
    history = json.loads(next(folders[1].glob("*_계산근거.json")).read_text(encoding="utf-8"))["history"]
    assert history["previous"] == folders[0].name
    assert history["differences"][0]["항목"] == "금액 차이 없음"
    assert all((inbox / name).read_bytes() == data for name, data in saved.items())
    assert len(list(inbox.iterdir())) == 2
    for number, document in enumerate(sorted(records(inbox), key=lambda d: d["run"]), 1):
        assert document == {
            "format": 1, "tool": "openhago-payroll", "at": document["at"],
            "biz_no": "0001234567", "client_name": "주식회사 가상예제", "work": "월 급여 계산",
            "period": "2026-11", "run": number, "what": "2026-11 귀속 급여대장과 명세서목록을 만들었음",
            "files": [str(folders[number - 1])], "needs_check": False,
        }
        assert before <= datetime.strptime(document["at"], "%Y-%m-%d %H:%M:%S") <= datetime.now()
    assert all(re.fullmatch(r"openhago-payroll_0001234567_2026-11_r[12]_\d{8}-\d{6}_.+\.json", p.name)
               for p in inbox.iterdir())


def test_absent_taxos_folder_is_not_created_and_is_silent(tmp_path, caplog, capsys):
    assert main(command("--output", str(tmp_path / "custom"))) == 0
    assert not (Path(os.environ["LOCALAPPDATA"]) / "TaxOS").exists()
    assert not (Path(os.environ["LOCALAPPDATA"]) / "OpenHago").exists()
    assert len(list((tmp_path / "custom").iterdir())) == 1
    assert not caplog.records and capsys.readouterr().err == ""


@pytest.mark.parametrize("workplace,expected", [("0001234567", "0001234567"), ("123456789", ""),
                                                ("12345678901", ""), ("demo", ""), ("123-45-678", "")])
def test_business_number_or_name_fallback(tmp_path, inputs, inbox, workplace, expected):
    export_payroll(run(tmp_path, inputs), tmp_path / "out", workplace=workplace, workplace_name="  가상상사  ")
    assert records(inbox)[0]["biz_no"] == expected
    assert records(inbox)[0]["client_name"] == "가상상사"


@pytest.mark.parametrize("name", [None, "", "  "])
def test_no_business_number_or_name_skips_with_reason(tmp_path, inputs, inbox, caplog, name):
    folder = export_payroll(run(tmp_path, inputs), tmp_path / "out", workplace_name=name)
    assert folder.is_dir() and not list(inbox.iterdir())
    assert "사업자번호와 사업장 표시 이름이 모두 없음" in caplog.text


def test_valid_number_without_name_records_missing_statements(tmp_path, inputs, inbox):
    export_payroll(run(tmp_path, inputs), workplace="0001234567")
    document = records(inbox)[0]
    assert document["client_name"] == "" and document["needs_check"] is True
    assert "미확인 규칙" not in document["check_note"] and "명세서 미생성 5명" in document["check_note"]


@pytest.mark.parametrize("missing", [False, True])
def test_needs_check_for_missing_statement_without_unverified_rules(tmp_path, inputs, inbox, missing):
    inputs = one_employee(inputs)
    inputs[0][0].update({"고용보험 피보험": "N", "실업급여 부과 대상": "N"})
    if missing:
        inputs[1][0].update({"계산유형": "시간", "근로시간": "", "단가": "10000", "계산식": "증빙"})
    result = run(tmp_path, inputs)
    assert not result.unverified
    folder = export_payroll(result, workplace="0001234567", workplace_name="가상상사")
    document = records(inbox)[0]
    assert document["needs_check"] is missing
    assert len(list(folder.glob("*.pdf"))) == (0 if missing else 1)
    if missing:
        assert document["check_note"] == "명세서 미생성 1명으로 명세서목록의 누락 이유 확인 필요."
    else:
        assert "check_note" not in document


@pytest.mark.parametrize("failure", ["create", "write", "rename"])
def test_inbox_failure_preserves_payroll_and_next_revision(tmp_path, inbox, monkeypatch, caplog, failure):
    assert main(command()) == 0
    saved = {p.name: p.read_bytes() for p in inbox.iterdir()}
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise PermissionError("injected TaxOS write failure")
        if failure == "create":
            patch.setattr(tool_results.tempfile, "NamedTemporaryFile", fail)
        elif failure == "write":
            def partial(document, stream, **kwargs):
                stream.write('{"format":')
                fail()
            patch.setattr(tool_results.json, "dump", partial)
        else:
            original = Path.rename
            def rename(source, target):
                if source.parent == inbox:
                    # The inbox never exposes a partial JSON file.
                    assert json.loads(source.read_text(encoding="utf-8"))["run"] == 2
                    assert Path(json.loads(source.read_text(encoding="utf-8"))["files"][0]).is_dir()
                    fail()
                return original(source, target)
            patch.setattr(Path, "rename", rename)
        assert main(command()) == 0
    assert "TaxOS 결과 기록 실패 (급여 결과는 보존됨)" in caplog.text
    assert {p.name: p.read_bytes() for p in inbox.iterdir()} == saved
    root = Path(os.environ["LOCALAPPDATA"]) / "OpenHago" / "payroll"
    assert len(list(root.iterdir())) == 2
    assert main(command()) == 0
    assert sorted(d["run"] for d in records(inbox)) == [1, 3]


def test_same_second_and_run_in_different_output_roots_never_overwrite(tmp_path, inputs, inbox, monkeypatch):
    class FrozenTime:
        @staticmethod
        def now():
            return datetime(2026, 12, 1, 15, 30, 0)
    monkeypatch.setattr(tool_results, "datetime", FrozenTime)
    result = run(tmp_path, inputs)
    for name in ("one", "two"):
        export_payroll(result, tmp_path / name, workplace="0001234567", workplace_name="가상상사")
    assert len(list(inbox.iterdir())) == 2
    assert {d["run"] for d in records(inbox)} == {1}
    assert len({d["files"][0] for d in records(inbox)}) == 2


def test_failed_payroll_does_not_record_completion(tmp_path, inbox, monkeypatch):
    import openhago.payroll_output as output
    def fail(*args):
        raise OSError("injected payroll failure")
    monkeypatch.setattr(output, "write_workbook", fail)
    assert main(command()) == 2
    assert not list(inbox.iterdir())
    assert not list((Path(os.environ["LOCALAPPDATA"]) / "OpenHago" / "payroll").iterdir())


def test_unset_localappdata_requires_explicit_output(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LOCALAPPDATA")
    assert main(command()) == 2
    assert "--output으로 폴더 지정 필요" in capsys.readouterr().err
    assert main(command("--output", str(tmp_path / "out"))) == 0
