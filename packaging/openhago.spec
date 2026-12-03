# PyInstaller 설정. scripts/build_windows.py가 부른다. 결과물은 build/ 아래에만 둔다.
from pathlib import Path

root = Path(SPECPATH).parent
data = root / "data" / "withholding"
datas = [
    (str(data / name), "data/withholding")
    for name in ("table.csv", "versions.csv", "formulas.csv", "audit.json", "SOURCE.md", "AUDIT.md")
] + [
    (str(root / "openhago" / "fonts"), "openhago/fonts"),
    (str(root / "LICENSE"), "."),
]
hidden = ["xlrd", "openpyxl", "reportlab.graphics.barcode.code128"]
excludes = ["pytest", "pdfplumber", "pypdf", "xlwt"]

gui = Analysis([str(root / "packaging" / "gui_entry.py")], pathex=[str(root)], datas=datas,
               hiddenimports=hidden, excludes=excludes)
cli = Analysis([str(root / "packaging" / "cli_entry.py")], pathex=[str(root)], datas=[],
               hiddenimports=hidden, excludes=excludes)
MERGE((gui, "OpenHago", "OpenHago"), (cli, "openhago-cli", "openhago-cli"))

gui_exe = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name="OpenHago", console=False)
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="openhago-cli", console=True)
COLLECT(gui_exe, gui.binaries, gui.datas, cli_exe, cli.binaries, cli.datas, name="OpenHago")
