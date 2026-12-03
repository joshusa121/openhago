"""Windows 압축 배포본 만들기(파이썬 설치 없이 실행).

python scripts/build_windows.py
필요: pip install -r requirements-build.txt  (PyInstaller)
결과: build/dist/OpenHago/ (OpenHago.exe 창, openhago-cli.exe 명령줄, 양식/)와 build/OpenHago-windows.zip
결과물은 저장소에 넣지 않는다(build/는 .gitignore). 마지막에 배포본 폴더에도 개인정보 검사를 돌린다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = BUILD / "dist"
BUNDLE = DIST / "OpenHago"
ZIP = BUILD / "OpenHago-windows.zip"

sys.path.insert(0, str(ROOT / "scripts"))
from make_templates import make_templates  # noqa: E402


def run(*args, **kwargs):
    print("+", " ".join(str(a) for a in args), flush=True)
    return subprocess.run([str(a) for a in args], check=True, cwd=ROOT, **kwargs)


def main():
    if sys.platform != "win32":
        sys.exit("Windows에서만 만든다.")
    if BUILD.exists():
        shutil.rmtree(BUILD)
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", DIST,
        "--workpath", BUILD / "work", ROOT / "packaging" / "openhago.spec")
    make_templates(BUNDLE / "양식")
    # 배포본에도 개인정보 검사. 금지어 목록(OPENHAGO_DENYLIST)이 있으면 함께 쓴다.
    run(sys.executable, ROOT / "scripts" / "privacy_check.py", "--dir", BUNDLE, env={**os.environ, "PYTHONUTF8": "1"})
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(BUNDLE.rglob("*")):
            if file.is_file():
                archive.write(file, Path("OpenHago") / file.relative_to(BUNDLE))
    folder = sum(f.stat().st_size for f in BUNDLE.rglob("*") if f.is_file())
    print(f"폴더 {folder / 1e6:.1f} MB, 압축 {ZIP.stat().st_size / 1e6:.1f} MB: {ZIP}")


if __name__ == "__main__":
    main()
