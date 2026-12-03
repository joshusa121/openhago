"""공개본 개인정보 검사: 임시 저장소에서 걸림·통과를 확인한다.
테스트 소스에 가짜 번호를 그대로 쓰면 검사기가 이 파일을 막으므로 실행 중에 이어 붙인다."""
import io
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import privacy_check as pc  # noqa: E402

FAKE_RRN = "900101" + "-" + "1234567"
FAKE_FOREIGN = "900101" + "-" + "5234567"
FAKE_BRN = "123" + "-" + "45" + "-" + "67890"


def make_repo(tmp_path, files):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "-m", "init"], check=True)
    return tmp_path


def run(root, *args, env_deny=None, monkeypatch=None):
    if monkeypatch is not None:
        if env_deny:
            monkeypatch.setenv(pc.DENYLIST_ENV, str(env_deny))
        else:
            monkeypatch.delenv(pc.DENYLIST_ENV, raising=False)
    out = io.StringIO()
    code = pc.run(["--root", str(root), *args], stdout=out)
    return code, out.getvalue()


def test_clean_repo_passes(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": "안녕 2026-11-30 3,500,000원 1234567890\n"})
    code, out = run(root, "--history", monkeypatch=monkeypatch)
    assert code == 0 and "통과" in out


@pytest.mark.parametrize("value", ["900101" + "-" + str(n) + "234567" for n in range(1, 9)])
def test_rrn_fails_and_is_masked(tmp_path, monkeypatch, value):
    root = make_repo(tmp_path, {"docs/a.md": f"첫 줄\n번호 {value} 입니다\n"})
    code, out = run(root, monkeypatch=monkeypatch)
    assert code == 1
    assert "docs/a.md:2" in out
    assert value not in out and value[:3] in out


def test_rrn_back_digit_outside_1_to_8_is_not_flagged(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": "900101" + "-" + "9234567\n"})
    assert run(root, monkeypatch=monkeypatch)[0] == 0


def test_rrn_allowlist(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": f"{FAKE_RRN}\n", "scripts/privacy-allowlist.txt": f"rrn {FAKE_RRN}\n"})
    assert run(root, monkeypatch=monkeypatch)[0] == 0


def test_brn_fails_unless_allowlisted(tmp_path, monkeypatch):
    root = make_repo(tmp_path / "x", {"a.md": f"사업자 {FAKE_BRN}\n"}) if (tmp_path / "x").mkdir() is None else None
    code, out = run(root, monkeypatch=monkeypatch)
    assert code == 1 and "a.md:1" in out and FAKE_BRN not in out
    root2 = make_repo(tmp_path / "y", {"a.md": f"{FAKE_BRN}\n", "scripts/privacy-allowlist.txt": f"brn {FAKE_BRN}\n"}) \
        if (tmp_path / "y").mkdir() is None else None
    assert run(root2, monkeypatch=monkeypatch)[0] == 0


def test_denylist_word_fails_without_printing_it(tmp_path, monkeypatch):
    word = "가상금지어" + "abc"
    deny = tmp_path / "deny.txt"
    deny.write_text(f"# 주석\n\n{word}\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    root = make_repo(repo, {"a.md": f"여기 {word.upper()} 있음\n"})
    code, out = run(root, env_deny=deny, monkeypatch=monkeypatch)
    assert code == 1 and "a.md:1" in out and word not in out and word.upper() not in out


def test_denylist_in_path_and_history_and_commit_message(tmp_path, monkeypatch):
    word = "가상금지어" + "xyz"
    deny = tmp_path / "deny.txt"
    deny.write_text(word + "\n", encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    root = make_repo(repo, {"a.md": f"지금은 깨끗\n{word}\n"})
    (root / "a.md").write_text("지금은 깨끗\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-qam", f"{word} 삭제"], check=True)
    assert run(root, env_deny=deny, monkeypatch=monkeypatch)[0] == 0           # 현재 파일은 깨끗
    code, out = run(root, "--history", env_deny=deny, monkeypatch=monkeypatch)  # 기록에는 남아 있다
    assert code == 1 and word not in out
    assert "커밋 메시지" in out and "a.md:2" in out


def test_denylist_missing_file_fails_and_unset_warns(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": "x\n"})
    assert run(root, env_deny=tmp_path / "없음.txt", monkeypatch=monkeypatch)[0] == 1
    assert run(root, monkeypatch=monkeypatch)[0] == 0
    assert run(root, "--require-denylist", monkeypatch=monkeypatch)[0] == 1


@pytest.mark.parametrize("name", ["work/a.txt", "outputs/r.csv", "docs/outputs/r.csv", "verify/x.md",
                                  "docs/보고.xlsx", "report.pdf", "dist/OpenHago.zip"])
def test_forbidden_paths(tmp_path, monkeypatch, name):
    root = make_repo(tmp_path, {name: "내용\n"})
    code, out = run(root, monkeypatch=monkeypatch)
    assert code == 1 and name.split("/")[0] in out or name in out


@pytest.mark.parametrize("name", ["examples/payroll/입력.xlsx", "data/withholding/sources/원본.pdf", "docs/network.md"])
def test_allowed_paths(tmp_path, monkeypatch, name):
    root = make_repo(tmp_path, {name: b"PK binary-ish\0\1\2" if name.endswith(("xlsx", "pdf")) else "x\n"})
    assert run(root, monkeypatch=monkeypatch)[0] == 0


def test_staged_only_sees_staged(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": "x\n"})
    (root / "b.md").write_text(FAKE_RRN + "\n", encoding="utf-8")
    assert run(root, "--staged", monkeypatch=monkeypatch)[0] == 0
    subprocess.run(["git", "-C", str(root), "add", "b.md"], check=True)
    assert run(root, "--staged", monkeypatch=monkeypatch)[0] == 1


def test_history_finds_removed_number_and_gz(tmp_path, monkeypatch):
    import gzip
    root = make_repo(tmp_path, {"a.md": f"{FAKE_RRN}\n", "s/p.html.gz": gzip.compress(f"<p>{FAKE_BRN}</p>".encode())})
    for name in ("a.md", "s/p.html.gz"):
        subprocess.run(["git", "-C", str(root), "rm", "-q", name], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                    "commit", "-qm", "삭제"], check=True)
    assert run(root, monkeypatch=monkeypatch)[0] == 0
    code, out = run(root, "--history", monkeypatch=monkeypatch)
    assert code == 1 and "a.md:1" in out and "p.html.gz:1" in out
    assert FAKE_RRN not in out and FAKE_BRN not in out


def test_urls_with_ten_digit_ids_are_not_business_numbers(tmp_path, monkeypatch):
    root = make_repo(tmp_path, {"a.md": "https://www.law.go.kr/x?lsJoLnkSeq=1019675433\n"})
    assert run(root, monkeypatch=monkeypatch)[0] == 0


def test_this_repository_passes(monkeypatch):
    """이 저장소 자체가 항상 통과해야 한다(금지어 목록이 있으면 함께)."""
    repo = Path(__file__).resolve().parents[1]
    code, out = run(repo, monkeypatch=monkeypatch)
    assert code == 0, out


def test_sensitive_filenames_are_detected_and_redacted(tmp_path, monkeypatch):
    word = "가상금지어" + "filename"
    deny = tmp_path / "deny.txt"
    deny.write_text(word, encoding="utf-8")
    repo = tmp_path / "repo"
    repo.mkdir()
    root = make_repo(repo, {f"docs/{word}.txt": FAKE_RRN,
                            f"docs/{FAKE_BRN}.txt": "clean",
                            f"docs/{FAKE_FOREIGN}.txt": "clean"})
    for args in ((), ("--staged",), ("--history",), ("--dir", str(root / "docs"))):
        if args == ("--staged",):
            (root / "docs" / f"{word}.txt").write_text(FAKE_BRN, encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        code, out = run(root, *args, env_deny=deny, monkeypatch=monkeypatch)
        assert code == 1
        assert word not in out
        assert all(value not in out for value in (FAKE_RRN, FAKE_BRN, FAKE_FOREIGN))
        assert "금지어" in out


@pytest.mark.parametrize("value", [FAKE_RRN, FAKE_FOREIGN, FAKE_BRN])
def test_number_in_filename_only(tmp_path, monkeypatch, value):
    root = make_repo(tmp_path, {f"docs/{value}.md": "clean"})
    code, out = run(root, "--history", monkeypatch=monkeypatch)
    assert code == 1 and value not in out
