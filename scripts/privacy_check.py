"""공개본 개인정보 검사. 하나라도 걸리면 종료 코드 1.

검사 항목
  1. 주민등록번호·외국인등록번호 형식 (뒷자리 첫 숫자 1~8). 허용 목록(scripts/privacy-allowlist.txt) 예외.
  2. 사업자등록번호 형식. 허용 목록에 없으면 실패.
  3. 저장소 밖 금지어 목록(환경변수 OPENHAGO_DENYLIST가 가리키는 파일). 파일 내용은 출력하지 않는다.
  4. 금지 경로(work/, outputs/ 등)와 예제 폴더 밖의 *.xlsx·*.xls·*.pdf.

출력에는 걸린 값의 앞 몇 글자만 찍는다.

사용
  python scripts/privacy_check.py              작업 폴더의 추적 파일 전체
  python scripts/privacy_check.py --staged     커밋 대기(staged) 파일 (pre-commit 훅)
  python scripts/privacy_check.py --history    git 기록 전체(모든 브랜치의 추가된 줄·경로·커밋 메시지)
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = "scripts/privacy-allowlist.txt"
DENYLIST_ENV = "OPENHAGO_DENYLIST"

# 연월일(월 01-12, 일 01-31) + 뒷자리 첫 숫자 1~8. 하이픈·공백은 선택.
RRN = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])([-\s]?)[1-8]\d{6}(?!\d)")
BRN_DASH = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{5}(?!\d)")
BRN_PLAIN = re.compile(r"(?<!\d)\d{10}(?!\d)")
URL = re.compile(r"https?://\S+")

# 결과물 경로. 루트 기준(앞에 /) 또는 어느 깊이든.
FORBIDDEN_ROOT_DIRS = ("work", "verify", "build", "dist", ".dryforge")
FORBIDDEN_ANY_DIRS = ("outputs", "__pycache__")
DOC_SUFFIXES = (".xlsx", ".xls", ".xlsm", ".pdf")
# 문서 파일이 있어도 되는 폴더: 가상 예제, 공식 법령 원본(출처 증거).
DOC_ALLOWED_PREFIXES = ("examples/", "data/withholding/sources/")

TEXT_SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ttf", ".zip", ".xlsx", ".xls", ".pdf", ".exe")


class Finding:
    def __init__(self, where, kind, shown, deny=None):
        self.where, self.kind, self.shown = redact_location(where, deny), kind, shown

    def __str__(self):
        return f"{self.where}: {self.kind} {self.shown}"


def mask(value: str) -> str:
    return value[:3] + "…"


def redact_location(value: str, deny=None) -> str:
    # 파일명 자체에도 민감한 값이 있을 수 있다. 본문 검출 위치도 같은 처리를 한다.
    for pattern in (RRN, BRN_DASH, BRN_PLAIN):
        value = pattern.sub(lambda m: mask(m.group()), value)
    for word in sorted(deny or (), key=len, reverse=True):
        value = re.sub(re.escape(word), "[비공개]", value, flags=re.IGNORECASE)
    return value


def brn_valid(digits: str) -> bool:
    weights = (1, 3, 7, 1, 3, 7, 1, 3, 5)
    total = sum(int(d) * w for d, w in zip(digits[:9], weights))
    total += (int(digits[8]) * 5) // 10
    return (10 - total % 10) % 10 == int(digits[9])


def rrn_valid(digits: str) -> bool:
    weights = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)
    total = sum(int(d) * w for d, w in zip(digits[:12], weights))
    return (11 - total % 11) % 10 == int(digits[12])


def load_allowlist(root: Path = ROOT, text: str | None = None):
    """줄마다 `rrn 번호` 또는 `brn 번호`. 하이픈은 무시. #은 주석."""
    allow = {"rrn": set(), "brn": set()}
    if text is None:
        path = root / ALLOWLIST
        text = path.read_text(encoding="utf-8") if path.exists() else ""
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        kind, _, value = line.partition(" ")
        if kind in allow:
            allow[kind].add(re.sub(r"\D", "", value))
    return allow


def load_denylist(path: str | None):
    if not path:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    return [w.strip().casefold() for w in lines if w.strip() and not w.lstrip().startswith("#")]


def scan_text(where_for_line, text: str, allow, deny, plain=True):
    """줄별 검사. where_for_line(줄번호) -> 위치 문자열."""
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        where = None

        def at():
            return where_for_line(number)

        for match in RRN.finditer(line):
            digits = re.sub(r"\D", "", match.group())
            # 하이픈·공백 없는 13자리는 오탐이 많아 검증 숫자가 맞을 때만 잡는다.
            if match.group(1) == "" and (not plain or not rrn_valid(digits)):
                continue
            if digits not in allow["rrn"]:
                findings.append(Finding(at(), "주민·외국인등록번호 형식", mask(digits), deny))
        for match in BRN_DASH.finditer(line):
            digits = re.sub(r"\D", "", match.group())
            if digits not in allow["brn"]:
                findings.append(Finding(at(), "허용 목록에 없는 사업자등록번호 형식", mask(digits), deny))
        urls = [m.span() for m in URL.finditer(line)]
        for match in (BRN_PLAIN.finditer(line) if plain else ()):
            digits = match.group()
            # 주소 안의 일련번호(예: 법령 링크 번호)는 숫자만 10자리여도 사업자번호가 아니다.
            if any(a <= match.start() < b for a, b in urls):
                continue
            if brn_valid(digits) and digits not in allow["brn"] and not RRN.search(line[max(0, match.start() - 3):match.end() + 7]):
                findings.append(Finding(at(), "허용 목록에 없는 사업자등록번호 형식(숫자만)", mask(digits), deny))
        if deny:
            folded = line.casefold()
            for index, word in enumerate(deny, 1):
                if word in folded:
                    findings.append(Finding(at(), "금지어 일치", f"(목록 {index}번째 항목)", deny))
    return findings


def path_findings(path: str, where: str, deny, allow=None):
    posix = PurePosixPath(path)
    parts = posix.parts
    found = scan_text(lambda n: where, path, allow or {"rrn": set(), "brn": set()}, None)
    for finding in found:
        finding.where = redact_location(where, deny)
    if parts and parts[0] in FORBIDDEN_ROOT_DIRS:
        found.append(Finding(where, "금지 경로", f"{parts[0]}/", deny))
    for directory in parts[:-1]:
        if directory in FORBIDDEN_ANY_DIRS:
            found.append(Finding(where, "금지 경로", f"{directory}/", deny))
            break
    if posix.suffix.lower() in DOC_SUFFIXES and not path.startswith(DOC_ALLOWED_PREFIXES):
        found.append(Finding(where, "예제 폴더 밖의 엑셀·PDF", posix.suffix.lower(), deny))
    if deny:
        folded = path.casefold()
        for index, word in enumerate(deny, 1):
            if word in folded:
                found.append(Finding(where, "금지어 일치(경로)", f"(목록 {index}번째 항목)", deny))
    return found


def decode(data: bytes, path: str):
    """검사할 텍스트. 이진 파일은 None. .gz는 풀어서 본다."""
    if path.lower().endswith(".gz"):
        try:
            data = gzip.decompress(data)
        except OSError:
            return None
    elif path.lower().endswith(TEXT_SKIP_SUFFIXES):
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def git(*args, root=ROOT, text=True):
    return subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", *args],
                          capture_output=True, check=True, **({"text": True, "encoding": "utf-8"} if text else {})).stdout


def tracked_files(root, staged):
    if staged:
        names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", root=root)
    else:
        names = git("ls-files", "-z", root=root)
    return [n for n in names.split("\0") if n]


def check_tree(root=ROOT, staged=False, deny=None, allow=None):
    allow = allow or load_allowlist(root)
    findings = []
    for name in tracked_files(root, staged):
        findings += path_findings(name, name, deny, allow)
        if name == ALLOWLIST:
            continue
        if staged:
            data = git("show", f":{name}", root=root, text=False)
        else:
            try:
                data = (Path(root) / name).read_bytes()
            except OSError:
                continue
        text = decode(data, name)
        if text is not None:
            findings += scan_text(lambda n, name=name: f"{name}:{n}", text, allow, deny)
    return findings


def check_dir(folder, deny=None, allow=None, allowed_doc_prefixes=("양식/",)):
    """git 밖의 폴더(배포본)를 검사한다. 이진 파일도 금지어는 바이트로 찾는다."""
    folder = Path(folder).resolve()
    allow = allow or load_allowlist(ROOT)
    findings = []
    for file in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = file.relative_to(folder).as_posix()
        for finding in path_findings(name, name, deny, allow):
            if finding.kind == "예제 폴더 밖의 엑셀·PDF" and name.startswith(allowed_doc_prefixes):
                continue
            findings.append(finding)
        data = file.read_bytes()
        text = decode(data, name)
        if text is not None:
            # 배포 도구가 넣은 제3자 파일(_internal/: 파이썬·라이브러리·시간대 자료)은 숫자만 쓴 번호는 보지 않는다.
            findings += scan_text(lambda n, name=name: f"{name}:{n}", text, allow, deny,
                                  plain=not name.startswith("_internal/"))
        elif deny:
            for index, word in enumerate(deny, 1):
                if word.encode("utf-8") in data.lower() or word.encode("utf-16-le") in data.lower():
                    findings.append(Finding(name, "금지어 일치(이진 파일)", f"(목록 {index}번째 항목)", deny))
    return findings


def check_history(root=ROOT, deny=None, allow=None):
    """모든 브랜치의 모든 커밋에서 추가된 줄·경로·커밋 메시지를 본다."""
    allow = allow or load_allowlist(root)
    findings = []
    seen_paths = set()
    out = git("log", "--all", "--no-color", "--no-renames", "-U0", "--format=@@COMMIT %H%n%B%n@@ENDMSG", "-p", root=root)
    commit = path = None
    in_message = False
    line_no = 0
    message = []
    for line in out.splitlines():
        if line.startswith("@@COMMIT "):
            commit, path, in_message, message = line[9:19], None, True, []
            continue
        if in_message:
            if line == "@@ENDMSG":
                in_message = False
                findings += scan_text(lambda n: f"{commit} 커밋 메시지:{n}", "\n".join(message), allow, deny)
            else:
                message.append(line)
            continue
        if line.startswith("diff --git "):
            path = None
        elif line.startswith("+++ "):
            if line == "+++ /dev/null":
                path = None
            else:
                path = line[6:] if line.startswith("+++ b/") else line[4:]
                if path not in seen_paths:
                    seen_paths.add(path)
                    findings += path_findings(path, f"{commit}:{path}", deny, allow)
        elif line.startswith("@@ ") and path:
            match = re.search(r"\+(\d+)", line)
            line_no = int(match.group(1)) if match else 0
        elif line.startswith("+") and path and path != ALLOWLIST:
            text = line[1:]
            if path.lower().endswith(TEXT_SKIP_SUFFIXES):
                line_no += 1
                continue
            findings += scan_text(lambda n, p=path, ln=line_no: f"{commit}:{p}:{ln}", text, allow, deny)
            line_no += 1
    # 압축 원본(.gz)과 이진 파일은 줄 비교가 안 되므로, 기록에 남은 각 판을 한 번씩 따로 본다.
    findings += _history_gz(root, deny, allow)
    return findings


def _history_gz(root, deny, allow):
    findings, seen = [], set()
    listing = git("log", "--all", "--no-renames", "--format=", "--name-only", "--diff-filter=AM", root=root)
    names = sorted({n for n in listing.splitlines() if n.lower().endswith(".gz")})
    for name in names:
        revs = git("log", "--all", "--format=%H", "--", name, root=root).split()
        for rev in revs:
            try:
                data = git("show", f"{rev}:{name}", root=root, text=False)
            except subprocess.CalledProcessError:
                continue
            key = hash(data)
            if key in seen:
                continue
            seen.add(key)
            text = decode(data, name)
            if text is not None:
                findings += scan_text(lambda n, r=rev, p=name: f"{r[:10]}:{p}:{n}", text, allow, deny)
    return findings


def run(argv=None, root=ROOT, stdout=None):
    out = stdout or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--staged", action="store_true", help="staged 파일만 검사")
    parser.add_argument("--history", action="store_true", help="git 기록 전체도 검사")
    parser.add_argument("--dir", help="git 밖의 폴더(배포본)를 검사. 양식/ 아래 엑셀은 허용")
    parser.add_argument("--require-denylist", action="store_true",
                        help=f"{DENYLIST_ENV}가 없거나 읽을 수 없으면 실패")
    parser.add_argument("--root", default=str(root), help="검사할 저장소 (기본: 이 저장소)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    deny = load_denylist(os.environ.get(DENYLIST_ENV))
    if deny is None:
        print(f"금지어 목록 파일을 읽을 수 없음 ({DENYLIST_ENV})", file=sys.stderr)
        return 1
    if not deny:
        message = f"{DENYLIST_ENV}가 없거나 비어 있어 금지어 검사를 건너뜀"
        if args.require_denylist:
            print(message, file=sys.stderr)
            return 1
        print(f"경고: {message}", file=sys.stderr)
    if args.dir:
        findings = check_dir(args.dir, deny)
        for finding in findings:
            print(finding, file=out)
        if findings:
            print(f"개인정보 검사 실패: {len(findings)}건", file=sys.stderr)
            return 1
        print(f"개인정보 검사 통과 (배포본 폴더; 금지어 {'검사함' if deny else '건너뜀'})", file=out)
        return 0
    findings = check_tree(root, args.staged, deny)
    if args.history:
        findings += check_history(root, deny)
    for finding in findings:
        print(finding, file=out)
    if findings:
        print(f"개인정보 검사 실패: {len(findings)}건", file=sys.stderr)
        return 1
    scope = "staged 파일" if args.staged else "추적 파일 전체"
    print(f"개인정보 검사 통과 ({scope}{' + git 기록' if args.history else ''}; 금지어 {'검사함' if deny else '건너뜀'})", file=out)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(run())
