"""Transcribe stored accessibility snapshots, never synthesize unseen amounts."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "docs/evidence/official-comparison"


def captures(name, prefix="OBSERVATION "):
    return [json.loads(line[len(prefix):]) for line in
            (ROOT / "outputs" / name).read_text(encoding="utf-8-sig").splitlines()
            if line.startswith(prefix)]


def write_json(name, data):
    (DEST / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def money(value):
    return int(value.replace(",", ""))


def tax_values(observation):
    tree, c = observation["tree"], observation["input"]
    # Verify the accepted result table, not just the editable input fields.
    assert f'- text: "{c["wage"]:,} 원"' in tree
    assert f'- text: "{c["family"]} 명"' in tree
    assert f'- text: "{c["children"]} 명"' in tree
    result = []
    for ratio in (80, 100, 120):
        pattern = (rf'- heading "{ratio}% 선택".*?- label: "소득세"\s*'
                   r'- text: "([\d,]+) 원"\s*- label: "지방소득세"\s*'
                   r'- text: "([\d,]+) 원"\s*- label: "납부세액의 합계액"\s*'
                   r'- text: "([\d,]+) 원"')
        match = re.search(pattern, tree, re.S)
        assert match, (c["employee"], ratio)
        income, local, total = map(money, match.groups())
        assert income + local == total
        result.append(dict(employee=c["employee"], ratio=ratio, income_tax=income,
                           local_income_tax=local, total=total))
    return result


def insurance_value(observation, label):
    match = re.search(r'textbox "' + re.escape(label) + r'"[^\n]*: "([\d,]+)"', observation["tree"])
    assert match, (observation["employee"], label)
    return money(match[1])


def main():
    tax = captures("tax-capture.txt")
    assert len(tax) == 24
    write_json("hometax-snapshots.json", tax)
    values = [value for observation in tax for value in tax_values(observation)]
    write_json("hometax-values.json", values)
    if not (ROOT / "outputs/insurance-capture.txt").stat().st_size:
        return
    insurance = captures("insurance-capture.txt")
    assert len(insurance) == 28
    write_json("4insure-snapshots.json", insurance)
    write_json("4insure-guides.json", captures("insurance-capture.txt", "GUIDE "))
    overrides = {o["employee"]: o for o in insurance if o["source"] == "4insure-pension"}
    records = []
    for o in insurance:
        if o["source"] != "4insure-all":
            continue
        pension = overrides.get(o["employee"], o)
        records.append(dict(employee=o["employee"],
                            pension=insurance_value(pension, "국민연금 근로자 부담금"),
                            health=insurance_value(o, "건강보험 근로자 부담금"),
                            care=insurance_value(o, "건강보험 장기요양 근로자 부담금"),
                            employment=insurance_value(o, "고용보험 근로자 부담금")))
    write_json("4insure-values.json", records)
    comwel = captures("comwel-capture.txt")
    assert len(comwel) == 24
    write_json("comwel-snapshots.json", comwel)
    write_json("comwel-values.json", [dict(employee=o["employee"], employment=insurance_value(o, "근로자 실업급여1")) for o in comwel])
    nhis = captures("nhis-capture.txt")
    assert len(nhis) == 24
    write_json("nhis-snapshots.json", nhis)
    nhis_values = []
    for o in nhis:
        text = o["visible_body"]
        base = re.search(r'보수월액\(월 기준\)\s+([\d,]+)원', text)
        assert base and money(base[1]) == o["input"]
        pair = re.search(r'건강보험료\s+([\d,]+)원\s+장기요양보험료\s+([\d,]+)원', text)
        total = re.search(r'① 보수월액보험료\(본인부담분 기준\)\s+([\d,]+)원', text)
        assert pair and total
        h, l = map(money, pair.groups())
        assert h + l == money(total[1])
        nhis_values.append(dict(employee=o["employee"], health=h, care=l, total=money(total[1])))
    write_json("nhis-values.json", nhis_values)
    print(f"Captured {len(values)} tax pairs, {len(records)} 4insure, {len(comwel)} COMWEL, {len(nhis)} NHIS rows")


if __name__ == "__main__":
    main()
