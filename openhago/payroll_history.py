"""Immutable per-workplace/month revisions and adjacent monetary differences."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from .payroll import serializable
from .withholding import CalculationError


def rule_identity(result):
    # Employee membership is not a rule change. Compare the set of rule versions
    # actually used, separately from employee amounts and input file hashes.
    taxes = sorted({(e["tax"]["version"], e["tax"]["table_sha256"]) for e in result.audit["employees"]})
    return serializable({"version": result.audit["version"], "rounding_policy": result.audit["rounding_policy"],
                         "tax_tables": taxes, "rules": result.audit["rules"]})


@contextmanager
def reserve_revision(root, result, workplace, workplace_name=""):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", workplace):
        raise CalculationError("사업장 식별자: 소문자 영숫자로 시작하는 소문자 영숫자/_/- 1~40자 필요")
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    prefix = f"{workplace}_{result.month}_r"
    lock = root / f".{workplace}_{result.month}.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise CalculationError(f"{lock}: 같은 사업장·월의 출력 작업 중; 중단된 작업이면 README 복구 절차 확인") from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(f"pid={os.getpid()}\n")
        versions = []
        for path in root.glob(prefix + "*"):
            match = re.fullmatch(re.escape(prefix) + r"([0-9]{6,})_.+", path.name)
            if not match or not path.is_dir():
                raise CalculationError(f"{path}: 결과 판 경로가 손상됨")
            versions.append((int(match[1]), path))
        versions.sort()
        if len({n for n, _ in versions}) != len(versions):
            raise CalculationError("같은 사업장·월의 중복 결과 판")
        previous = None
        if versions:
            number, prior_path = versions[-1]
            files = list(prior_path.glob("*_계산근거.json"))
            try:
                if len(files) != 1:
                    raise ValueError("계산근거 JSON은 한 개여야 함")
                prior = json.loads(files[0].read_text(encoding="utf-8"))
                previous = prior["history"]
                if (previous["schema"], previous["workplace"], previous["month"], previous["revision"]) != (
                        1, workplace, result.month, number):
                    raise ValueError("사업장·월·판 정보 불일치")
                if not isinstance(previous["ledger"], list) or not previous["ledger"]:
                    raise ValueError("급여대장 스냅샷 누락")
                for row in previous["ledger"]:
                    if not isinstance(row["사번"], str) or not isinstance(row["성명"], str):
                        raise ValueError("사원 정보 손상")
                    required_amounts = [k for k, v in result.ledger[0].items() if type(v) is int]
                    if any(type(row.get(k)) is not int for k in required_amounts):
                        raise ValueError("급여대장 금액 스냅샷 손상")
                if len({r["사번"] for r in previous["ledger"]}) != len(previous["ledger"]):
                    raise ValueError("이전 판 사번 중복")
                if not isinstance(previous["input_hashes"], list) or not isinstance(previous["rules"], dict):
                    raise ValueError("원자료/규칙 스냅샷 손상")
                if [s["role"] for s in previous["input_hashes"]] != ["employees", "payments"]:
                    raise ValueError("원자료 역할 손상")
                if any(not isinstance(s["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", s["sha256"])
                       for s in previous["input_hashes"]):
                    raise ValueError("원자료 해시 손상")
                if set(previous["rules"]) != {"version", "rounding_policy", "tax_tables", "rules"}:
                    raise ValueError("규칙 스냅샷 누락")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise CalculationError(f"{prior_path}: 이전 판을 읽을 수 없음; 보존본 확인 필요: {exc}") from exc
        revision = versions[-1][0] + 1 if versions else 1
        current = {"schema": 1, "workplace": workplace, "workplace_name": workplace_name,
                   "month": result.month, "revision": revision,
                   "created_at": datetime.now(timezone.utc).isoformat(),
                   "previous": versions[-1][1].name if versions else None,
                   "input_hashes": [{"role": role, "sha256": source["sha256"], "file": source["file"]}
                                    for role, source in zip(("employees", "payments"), result.audit["sources"], strict=True)],
                   "rules": rule_identity(result), "ledger": result.ledger}
        def hashes(snapshot):
            return [(s["role"], s["sha256"]) for s in snapshot["input_hashes"]]
        current["input_changed"] = previous is not None and hashes(previous) != hashes(current)
        current["rules_changed"] = previous is not None and previous["rules"] != current["rules"]
        current["statement_changed"] = previous is not None and previous.get("workplace_name", "") != workplace_name
        rows = difference_rows(current, previous, result.status)
        current["differences"] = rows
        yield root / f"{prefix}{revision:06d}_{result.status}", current, rows
    finally:
        lock.unlink()


def difference_rows(current, previous, status):
    input_change, rule_change = current["input_changed"], current["rules_changed"]
    cause = ("최초 실행" if previous is None else "원자료 및 규칙 변경" if input_change and rule_change else
             "원자료 변경" if input_change else "규칙 변경" if rule_change else "원자료·규칙 동일")
    base = {"검증 상태": status, "사업장": current.get("workplace_name", ""), "귀속월": current["month"],
            "이전 판": previous["revision"] if previous else "", "현재 판": current["revision"],
            "원자료 변경": "Y" if input_change else "N", "규칙 변경": "Y" if rule_change else "N",
            "변경 구분": cause, "사번": "", "성명": "", "항목": "", "이전 금액": "", "현재 금액": "", "차이": "",
            "이전 값": "", "현재 값": ""}
    if previous is None:
        return [{**base, "항목": "최초 실행 (비교 대상 없음)"}]
    old = {r["사번"]: r for r in previous["ledger"]}
    new = {r["사번"]: r for r in current["ledger"]}
    rows = []
    for eid in sorted(old.keys() | new.keys()):
        before, after = old.get(eid, {}), new.get(eid, {})
        fields = {k for row in (before, after) for k, value in row.items()
                  if type(value) is int and k not in ("가족 수", "자녀 수", "비율")}
        for field in sorted(fields):
            a, b = before.get(field), after.get(field)
            if a == b:
                continue
            rows.append({**base, "사번": eid, "성명": (after or before)["성명"], "항목": field,
                         "변경 구분": cause + (" / 사원 추가" if not before else " / 사원 제외" if not after else ""),
                         "이전 금액": a if a is not None else "", "현재 금액": b if b is not None else "",
                         "차이": (b or 0) - (a or 0)})
    if current.get("statement_changed"):
        rows.append({**base, "변경 구분": "사업장 표시 이름 변경", "항목": "사업장 표시 이름",
                     "이전 값": previous.get("workplace_name", ""), "현재 값": current["workplace_name"]})
    return rows or [{**base, "항목": "금액 차이 없음"}]
