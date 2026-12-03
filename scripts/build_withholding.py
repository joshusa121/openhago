"""Generate the shared CSVs from the pinned law.go.kr PDFs; no manual table data.

Production extraction: pdfplumber's ruled-cell geometry (pdfminer engine).
Independent audit: pypdf's content-stream text and line grammar, with no cell reuse.
Run from any directory. Existing sources are used offline; --download fetches and
checks the pinned SHA-256 before replacing any local source. For archived HTML,
an asset URL cache timestamp may change; only that difference is ignored, and
the hash-verified archived bytes are retained (never the modified response).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import re
from pathlib import Path
from urllib.request import urlopen

import pdfplumber
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "withholding"
TABLE_FIELDS = ["판 번호", "구간 하한", "구간 상한"] + [f"가족 {i}명" for i in range(1, 12)]
VERSION_FIELDS = [
    "판 번호", "개정령 시행일", "원천징수 적용 시작일", "원천징수 적용 종료일",
    "법령명", "조", "개정 대통령령 번호", "공포일", "출처 URL", "확인일", "확인 방법",
    "대조 기록 파일 이름", "자녀 차감액 1명", "자녀 차감액 2명", "3명 이상 1명당 추가액",
    "표 본문 행 수", "표 본문 SHA-256", "급여 구간 단위 변환",
]
FORMULA_FIELDS = ["판 번호", "구간 하한", "구간 상한", "가산액", "계수", "원본 산식 문장"]
VERSIONS = [
    ("2026-01", "2026-01-01", "2026-01-01", "2026-02-28", "36000", "2025-12-31"),
    ("2026-03", "2026-02-27", "2026-03-01", "", "36129", "2026-02-27"),
]
NUM = re.compile(r"[0-9]+(?:,[0-9]{3})*")


def number(s: str) -> int:
    if not NUM.fullmatch(s):
        raise ValueError(f"Not an original integer cell: {s!r}")
    return int(s.replace(",", ""))


def csv_bytes(fields, rows) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def source_bytes(path: Path, info: dict, download: bool) -> bytes:
    """Verify immutable bytes, tolerating only HTML asset cache timestamps.

    A timestamp-only response cannot reconstruct the pinned snapshot. Accept it
    only with a hash-verified local original, which remains the returned data.
    Any change to legal text or other markup still fails closed.
    """
    if not download:
        blob = path.read_bytes()
    else:
        response = urlopen(info["url"], timeout=60).read()
        blob = gzip.compress(response, mtime=0) if info.get("compression") == "gzip" else response
        if digest(blob) != info["sha256"] and path.name.endswith(".html.gz") and path.exists():
            archived = path.read_bytes()
            if digest(archived) == info["sha256"]:
                # These query values affect CSS/JS cache invalidation, not law text.
                timestamp = rb'(/LSW/assets/[^\s"\'<>?]+\.(?:js|css)\?Time=)[0-9]+'
                original = gzip.decompress(archived)
                if re.sub(timestamp, rb'\g<1>PINNED', response) == re.sub(timestamp, rb'\g<1>PINNED', original):
                    blob = archived
    if digest(blob) != info["sha256"]:
        raise ValueError(f"Source SHA-256 mismatch: {path.name}")
    return blob


def extract_cells(path: Path):
    rows, dashes, formulas, locations = [], [], [], []
    with pdfplumber.open(path) as pdf:
        first = pdf.pages[0].extract_text()
        children = [number(x) for x in re.findall(r"자녀가 [12]명인 경우 : ([\d,]+)원", first)]
        children.append(number(re.search(r"1명당 ([\d,]+)원", first)[1]))
        if len(children) != 3:
            raise ValueError("Child deduction text did not match")
        paragraph = pdf.pages[1].extract_text().split("5. ")[0]
        family_sentence = " ".join(paragraph.split())
        if not family_sentence.startswith("4. ") or "× 11명을 초과하는 가족의 수" not in family_sentence:
            raise ValueError("Family formula did not match")
        # Blank bounds distinguish the non-salary family adjustment row.
        formulas.append(["", "", 0, "-1", family_sentence])
        for page_no, page in enumerate(pdf.pages[1:], 2):
            table = page.extract_tables()[0]
            for cells in table:
                if len(cells) != 13 or not cells[0]:
                    continue
                label = cells[0]
                if NUM.fullmatch(label):
                    lo, hi = number(label) * 1000, number(cells[1]) * 1000
                elif label == "10,000천원":
                    lo, hi = 10_000_000, 10_000_001
                elif "천원 초과" in label:
                    bounds = re.findall(r"([\d,]+)천원", label)
                    sentence = cells[2]
                    additions = re.findall(r"\(([\d,]+)원\)", sentence)
                    percentages = re.findall(r"(\d+)%", sentence)
                    if len(additions) != 1 or not percentages:
                        raise ValueError(f"Unrecognized formula: {sentence}")
                    coefficient = "*".join(f"0.{int(x):02d}" for x in percentages)
                    formulas.append([number(bounds[0]) * 1000,
                                     number(bounds[1]) * 1000 if len(bounds) == 2 else "",
                                     number(additions[0]), coefficient, sentence])
                    continue
                else:
                    continue
                amounts = []
                for family, value in enumerate(cells[2:], 1):
                    if value == "-":
                        dashes.append({"row": len(rows) + 1, "lower_won": lo,
                                       "family": family, "pdf_page": page_no})
                        amounts.append(0)
                    else:
                        amounts.append(number(value))  # Empty/None must fail, not become zero.
                rows.append([lo, hi, *amounts])
                locations.append(page_no)
    if len(formulas) != 7 or not rows or rows[-1][0] != 10_000_000:
        raise ValueError("Incomplete original")
    return rows, dashes, formulas, children, locations


def independent_text(path: Path):
    """Read the PDF afresh with a different engine and no pdfplumber positions."""
    reader = PdfReader(path)
    rows, dashes = [], []
    regular = re.compile(r"([\d,]+) +([\d,]+)((?: +(?:[\d,]+|-)){11})")
    single = re.compile(r"10,000천원((?: +[\d,]+){11})")
    for page_no, page in enumerate(reader.pages[1:], 2):
        for line in page.extract_text().splitlines():
            match = regular.fullmatch(line.strip())
            anchor = single.fullmatch(line.strip())
            if match:
                lower = int(match[1].replace(",", "")) * 1000
                upper = int(match[2].replace(",", "")) * 1000
                tokens = match[3].split()
            elif anchor:
                lower, upper = 10000000, 10000001
                tokens = anchor[1].split()
            else:
                continue
            values = []
            for family, token in enumerate(tokens, 1):
                if token == "-":
                    dashes.append({"row": len(rows) + 1, "lower_won": lower,
                                   "family": family, "pdf_page": page_no})
                    values.append(0)
                else:
                    values.append(int(token.replace(",", "")))
            rows.append([lower, upper, *values])
    return rows, dashes, reader


def build(output: Path = DATA, download: bool = False):
    manifest = json.loads((DATA / "sources" / "manifest.json").read_text(encoding="utf-8"))
    for filename, info in manifest.items():
        path = DATA / "sources" / filename
        blob = source_bytes(path, info, download)
        if download:
            path.write_bytes(blob)
    all_rows, all_formulas, version_rows, extracted = [], [], [], {}
    audit = {"checked_on": "2026-12-01", "generation": "pdfplumber ruled-cell geometry",
             "independent_audit": "pypdf content-stream text with independent line parser",
             "versions": {}}
    for version, effective, start, end, decree, published in VERSIONS:
        path = DATA / "sources" / f"{version}.pdf"
        rows, dashes, formulas, children, pages = extract_cells(path)
        other_rows, other_dashes, reader = independent_text(path)
        if rows != other_rows or dashes != other_dashes:
            raise ValueError(f"Independent comparison failed: {version}")
        # Independently compare the actual source sentences and child amounts, too.
        flat_text = re.sub(r"\s", "", "".join(p.extract_text() for p in reader.pages))
        for *_, sentence in formulas:
            if re.sub(r"\s", "", sentence) not in flat_text:
                raise ValueError(f"Formula sentence differs between extractors: {sentence}")
        for amount in children:
            if f"{amount:,}원" not in reader.pages[0].extract_text():
                raise ValueError("Child deduction differs between extractors")
        gaps = [[a[1], b[0]] for a, b in zip(rows, rows[1:]) if a[1] != b[0]]
        if gaps or any(row[0] >= row[1] for row in rows):
            raise ValueError(f"Gap/overlap: {gaps}")
        extracted[version] = rows
        all_rows.extend([[version, *row] for row in rows])
        all_formulas.extend([[version, *row] for row in formulas])
        audit["versions"][version] = {
            "rows": len(rows), "regular_rows": len(rows) - 1, "single_value_rows": 1,
            "compared_numeric_cells": len(rows) * 13,
            "original_numeric_cells": len(rows) * 13 - 1,
            "compared_tax_cells": len(rows) * 11, "different_cells": 0,
            "blank_tax_cells": 0, "dash_cells": dashes, "dash_count": len(dashes),
            "gap_or_overlap_count": len(gaps), "pdf_page_by_row": pages,
            "formula_sentences_compared": len(formulas), "child_deductions": children,
            "source_sha256": digest(path.read_bytes()),
        }
        version_rows.append([version, effective, start, end, "소득세법 시행령", "별표 2",
                             decree, published, manifest[path.name]["url"], "2026-12-01",
                             "법제처 원본 PDF를 pdfplumber로 추출하고 pypdf로 전 칸 독립 대조",
                             "AUDIT.md; audit.json", *children, len(rows), "", "천원 → 원"])
    table_blob = csv_bytes(TABLE_FIELDS, all_rows)
    table_sha = digest(table_blob)
    for row in version_rows:
        row[-2] = table_sha  # Whole shared table.csv bytes, including header and both versions.
    before, after = extracted.values()
    if len(before) != len(after):
        raise ValueError("Version row count differs; manual review required")
    audit["between_versions"] = {
        "body_equal_excluding_version_id": before == after,
        "different_cells": sum(x != y for a, b in zip(before, after) for x, y in zip(a, b)),
        "compared_cells": len(before) * 13,
    }
    audit["table_sha256"] = table_sha
    audit["table_rows_total"] = len(all_rows)
    output.mkdir(parents=True, exist_ok=True)
    outputs = {"table.csv": table_blob,
               "versions.csv": csv_bytes(VERSION_FIELDS, version_rows),
               "formulas.csv": csv_bytes(FORMULA_FIELDS, all_formulas),
               "audit.json": (json.dumps(audit, ensure_ascii=False, indent=2) + "\n").encode("utf-8")}
    # Re-read serialized CSV bytes and compare every numeric cell with the independent PDF path.
    serialized = list(csv.reader(io.StringIO(table_blob.decode("utf-8"))))[1:]
    for version, *_ in VERSIONS:
        actual = [[int(x) for x in row[1:]] for row in serialized if row[0] == version]
        expected, _, _ = independent_text(DATA / "sources" / f"{version}.pdf")
        if actual != expected:
            raise ValueError("Serialized CSV comparison failed")
    for filename, blob in outputs.items():
        (output / filename).write_bytes(blob)
    print(json.dumps({"table_rows": len(all_rows), "sha256": table_sha,
                      "differences": audit["between_versions"]["different_cells"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", type=Path, default=DATA)
    args = parser.parse_args()
    build(args.output, args.download)
