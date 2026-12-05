"""Independent review: values transcribed from law.go.kr PDF renderings.

No expected tax is obtained from calculate(), the CSV, or the build extractor.
See docs/04-간이세액표-독립-검증.md for sampling and source provenance.
"""
import csv
from decimal import Decimal
from fractions import Fraction
import gzip
import hashlib
from io import BytesIO
from pathlib import Path

import pytest

from openhago import CalculationError, calculate
from scripts import build_withholding as build

DATA = Path(__file__).resolve().parents[1] / "data/withholding"

# 12 randomly selected rows and 5 randomly selected family columns per edition.
# Seed 20261201 / 20261202; rendered originals were read before transcribing.
SAMPLES = [
    ("2026-01", 970000, (2,3,5,7,8), (0,0,0,0,0)),
    ("2026-01", 1120000, (3,5,6,9,10), (0,0,0,0,0)),
    ("2026-01", 1210000, (5,7,8,9,10), (0,0,0,0,0)),
    ("2026-01", 1490000, (2,5,6,10,11), (4160,0,0,0,0)),
    ("2026-01", 1500000, (1,5,7,8,9), (8920,0,0,0,0)),
    ("2026-01", 1570000, (1,3,5,7,10), (10360,0,0,0,0)),
    ("2026-01", 1740000, (1,3,5,6,8), (13880,1440,0,0,0)),
    ("2026-01", 2020000, (3,6,7,8,9), (6990,0,0,0,0)),
    ("2026-01", 2400000, (3,4,5,7,11), (14530,11160,7780,1030,0)),
    ("2026-01", 2440000, (3,5,7,8,9), (15330,8580,1830,0,0)),
    ("2026-01", 2600000, (3,4,5,9,11), (18650,15270,11900,0,0)),
    ("2026-01", 3700000, (1,2,4,5,6), (151670,126670,64980,51860,38730)),
    ("2026-03", 815000, (1,2,3,6,9), (0,0,0,0,0)),
    ("2026-03", 830000, (2,3,6,9,11), (0,0,0,0,0)),
    ("2026-03", 1450000, (2,6,7,8,11), (3330,0,0,0,0)),
    ("2026-03", 1760000, (1,5,7,8,9), (14290,0,0,0,0)),
    ("2026-03", 2460000, (3,4,7,9,11), (15730,12350,2230,0,0)),
    ("2026-03", 2470000, (3,4,5,6,7), (15920,12550,9170,5800,2420)),
    ("2026-03", 3260000, (3,4,7,8,11), (43420,35270,19520,15870,5740)),
    ("2026-03", 3460000, (2,3,4,5,10), (97330,59330,46210,36380,13210)),
    ("2026-03", 6800000, (3,6,7,8,9), (515110,445070,426320,407570,388820)),
    ("2026-03", 7460000, (3,4,5,8,11), (654500,624500,594500,504500,438440)),
    ("2026-03", 8280000, (1,3,4,7,8), (1023010,827680,797680,707680,677680)),
    ("2026-03", 9580000, (1,2,3,7,9), (1367490,1292370,1111290,991290,931290)),
]

BOUNDARIES = [
    (770000,775000,(0,0,0,0,0,0,0,0,0,0,0)),
    (775000,780000,(0,0,0,0,0,0,0,0,0,0,0)),
    (1495000,1500000,(8760,4260,0,0,0,0,0,0,0,0,0)),
    (1500000,1510000,(8920,4420,0,0,0,0,0,0,0,0,0)),
    (1510000,1520000,(9120,4620,0,0,0,0,0,0,0,0,0)),
    (2990000,3000000,(73060,55560,31450,26200,20950,16790,13410,10040,6660,3290,0)),
    (3000000,3020000,(74350,56850,31940,26690,21440,17100,13730,10350,6980,3600,0)),
    (3020000,3040000,(76060,58560,32600,27350,22100,17530,14150,10780,7400,4030,0)),
    (9980000,10000000,(1503990,1428170,1198650,1168650,1138650,1108650,1078650,1048650,1018650,988650,958650)),
    (10000000,10000001,(1507400,1431570,1200840,1170840,1140840,1110840,1080840,1050840,1020840,990840,960840)),
]


@pytest.fixture(scope="module")
def csv_rows():
    with (DATA / "table.csv").open(encoding="utf-8", newline="") as stream:
        return {(r["판 번호"], int(r["구간 하한"])): r for r in csv.DictReader(stream)}


@pytest.mark.parametrize("version,wage,families,expected", SAMPLES)
def test_visually_transcribed_random_cells(csv_rows, version, wage, families, expected):
    row = csv_rows[version, wage]
    assert tuple(int(row[f"가족 {n}명"]) for n in families) == expected


@pytest.mark.parametrize("version", ["2026-01", "2026-03"])
@pytest.mark.parametrize("lo,hi,expected", BOUNDARIES)
def test_visually_transcribed_boundary_rows(csv_rows, version, lo, hi, expected):
    row = csv_rows[version, lo]
    assert int(row["구간 상한"]) == hi
    assert tuple(int(row[f"가족 {n}명"]) for n in range(1,12)) == expected


# Hand arithmetic, using rows different from docs/01's three worked employees.
# wage, family, children, ratio, date, T, C, scaled, I0, I, local
CASES = [
    (774999,1,0,100,"2026-03-01",0,0,"0",0,0,0),
    (775000,1,0,100,"2026-03-01",0,0,"0",0,0,0),
    (1499999,1,0,100,"2026-03-01",8760,0,"8760",8760,8760,870),
    (1500000,1,0,100,"2026-03-01",8920,0,"8920",8920,8920,890),
    (1509999,1,0,100,"2026-03-01",8920,0,"8920",8920,8920,890),
    (1510000,1,0,100,"2026-03-01",9120,0,"9120",9120,9120,910),
    (2999999,2,0,100,"2026-03-01",55560,0,"55560",55560,55560,5550),
    (3000000,2,0,100,"2026-03-01",56850,0,"56850",56850,56850,5680),
    (3019999,2,0,100,"2026-03-01",56850,0,"56850",56850,56850,5680),
    (3020000,2,0,100,"2026-03-01",58560,0,"58560",58560,58560,5850),
    (9999999,2,0,100,"2026-03-01",1428170,0,"1428170",1428170,1428170,142810),
    (10000000,2,0,100,"2026-03-01",1431570,0,"1431570",1431570,1431570,143150),
    (2470000,3,0,80,"2026-03-01",15920,0,"12736",12730,12730,1270),
    (2470000,3,0,120,"2026-03-01",15920,0,"19104",19100,19100,1910),
    (1900000,4,0,80,"2026-03-01",1240,0,"992",990,0,0),
    (1075000,1,0,80,"2026-03-01",1250,0,"1000",1000,1000,100),
    (3260000,3,1,80,"2026-02-28",43420,12500,"24736",24730,24730,2470),
    (3260000,3,1,80,"2026-03-01",43420,20830,"18072",18070,18070,1800),
    (3260000,4,2,120,"2026-02-28",35270,29160,"7332",7330,7330,730),
    (3260000,4,2,120,"2026-03-01",35270,45830,"0",0,0,0),
    (3700000,12,0,100,"2026-03-01",11290,0,"11290",11290,11290,1120),
    (3700000,16,0,100,"2026-03-01",-2190,0,"0",0,0,0),
]


@pytest.mark.parametrize("w,n,c,ratio,day,t,deduction,scaled,i0,income,local", CASES)
def test_independent_hand_calculations(w,n,c,ratio,day,t,deduction,scaled,i0,income,local):
    r = calculate(w,n,c,day,ratio)
    assert (r.table_tax,r.child_deduction,r.after_ratio) == (t,deduction,Fraction(scaled))
    assert (r.income_after_truncation,r.income_tax,r.local_income_tax) == (i0,income,local)
    assert r.small_amount_non_collection == (i0 < 1000)
    assert r.after_child_deduction == max(0,t-deduction)
    assert r.local_before_truncation == Fraction(income,10)


# Family 12: T10 = 960840 - (990840 - 960840) = 930840.
# Each endpoint's T is independently evaluated from the six printed formulas.
HIGH = [
    (10000000,"930840",None),
    (10000001,"955840.343",(10000000,14000000)),
    (14000000,"2327840",(10000000,14000000)),
    (14000001,"2327840.3724",(14000000,28000000)),
    (28000000,"7541440",(14000000,28000000)),
    (28000001,"7541440.392",(28000000,30000000)),
    (30000000,"8325440",(28000000,30000000)),
    (30000001,"8325440.4",(30000000,45000000)),
    (45000000,"14325440",(30000000,45000000)),
    (45000001,"14325440.42",(45000000,87000000)),
    (87000000,"31965440",(45000000,87000000)),
    (87000001,"31965440.45",(87000000,None)),
    (100000000,"37815440",(87000000,None)),
]


@pytest.mark.parametrize("day,deduction", [("2026-02-28",54160),("2026-03-01",79160)])
@pytest.mark.parametrize("w,t,interval", HIGH)
def test_independent_high_income_with_family_and_children(w,t,interval,day,deduction):
    r = calculate(w,12,3,day,80)
    # A separate decimal calculation checks the production rational arithmetic.
    scaled = (Decimal(t)-deduction)*Decimal("0.8")
    income = int(scaled // 10)*10
    local = int(Decimal(income)/100)*10
    assert r.table_tax == Fraction(t)
    assert r.family_adjustment == 30000
    assert r.child_deduction == deduction
    assert r.after_ratio == Fraction(scaled)
    assert (r.income_tax,r.local_income_tax) == (income,local)
    assert r.formula_interval == interval
    assert r.formula_sentence is not None if interval else r.formula_sentence is None


@pytest.mark.parametrize("w,n,c,day", [
    (0,1,1,"2026-03-01"),(1,0,0,"2026-03-01"),(769999,1,0,"2027-03-01"),
    (-1,1,0,"2026-03-01"),(3000000,0,0,"2026-03-01"),
    (3000000,2,3,"2026-03-01"),(3000000,2,2,"2026-03-01"),
    (3000000,1,0,"2027-01-01"),(3000000,1,0,"2030-12-31"),
])
def test_independent_unsupported_inputs(w,n,c,day):
    with pytest.raises(CalculationError):
        calculate(w,n,c,day)


@pytest.mark.parametrize("change", ["timestamp", "law", "corrupt_archive"])
def test_download_timestamp_tolerance_does_not_weaken_legal_verification(tmp_path, monkeypatch, change):
    original = b'<script src="/LSW/assets/js/common/common.js?Time=123"></script><p>Tax 12500</p>'
    archived = gzip.compress(original,mtime=0)
    path = tmp_path / "history.html.gz"
    path.write_bytes(archived if change != "corrupt_archive" else gzip.compress(b"corrupt",mtime=0))
    info = {"url":"https://law.go.kr/example","compression":"gzip","sha256":hashlib.sha256(archived).hexdigest()}
    fresh = original.replace(b"Time=123",b"Time=456")
    if change == "law":
        fresh = fresh.replace(b"12500",b"20830")
    monkeypatch.setattr(build,"urlopen",lambda *a,**kw: BytesIO(fresh))
    if change == "timestamp":
        assert build.source_bytes(path,info,True) == archived
    else:
        with pytest.raises(ValueError,match="SHA-256 mismatch"):
            build.source_bytes(path,info,True)
