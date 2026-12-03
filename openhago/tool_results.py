"""Optional TaxOS v1 completion records; payroll publication is independent."""
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import tempfile

from .payroll import WARNING
from .withholding import CalculationError


LOGGER = logging.getLogger(__name__)
TOOL = "openhago-payroll"


def default_output():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise CalculationError("LOCALAPPDATA가 없어 기본 결과 폴더를 정할 수 없음; --output으로 폴더 지정 필요")
    return Path(local) / "OpenHago" / "payroll"


def write_taxos_result(result, target, history, slips):
    """Write a new UTF-8 record only after the complete payroll folder exists.

    Do not create the TaxOS inbox or mutate any published record. Temporary
    files use an exclusive random name; the final name retains that suffix so
    runs completed in the same second (even under other roots) stay distinct.
    """
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return
    inbox = Path(local) / "TaxOS" / "tool-results"
    temporary = None
    try:
        if not inbox.is_dir():
            return
        biz_no = history["workplace"] if re.fullmatch(r"[0-9]{10}", history["workplace"]) else ""
        client_name = history["workplace_name"]
        if not biz_no and not client_name:
            LOGGER.warning("TaxOS 결과 기록 생략: 숫자 10자리 사업자번호와 사업장 표시 이름이 모두 없음")
            return
        missing = sum(not slip["파일"] for slip in slips)
        reasons = []
        if WARNING in result.status:
            reasons.append("미확인 규칙이 있어 신고에 사용할 수 없음")
        if missing:
            reasons.append(f"명세서 미생성 {missing}명으로 명세서목록의 누락 이유 확인 필요")
        now = datetime.now()  # TaxOS v1 requires this PC's local time.
        document = {
            "format": 1,
            "tool": TOOL,
            "at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "biz_no": biz_no,
            "client_name": client_name,
            "work": "월 급여 계산",
            "period": result.month,
            "run": history["revision"],
            "what": f"{result.month} 귀속 급여대장과 명세서목록을 만들었음",
            "files": [str(target.resolve())],
            "needs_check": bool(reasons),
        }
        if reasons:
            document["check_note"] = "; ".join(reasons) + "."
        prefix = f"{TOOL}_{biz_no}_{result.month}_r{history['revision']}_{now:%Y%m%d-%H%M%S}_"
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         prefix=prefix, suffix=".tmp", dir=inbox, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(document, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        destination = temporary.with_suffix(".json")
        if destination.exists():
            raise FileExistsError(f"기존 TaxOS 결과 기록을 보존함: {destination}")
        temporary.rename(destination)
    except (OSError, ValueError) as exc:
        LOGGER.warning("TaxOS 결과 기록 실패 (급여 결과는 보존됨): %s", exc)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as exc:
                LOGGER.warning("TaxOS 임시 기록 정리 실패: %s", exc)
