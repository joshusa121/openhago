# TaxOS 결과 연결 구현·검증

2026-12-01. 작업 브랜치 `joshusa121/taxos-link`.
형식 원본 `TaxOS 프로젝트의 docs/tool-results-format.md` (v1)을 읽고 적용했다. TaxOS 프로젝트 및 실제 TaxOS 결과 폴더는 변경하지 않았다. 계산 규칙, `data/withholding/`, `docs/01`, `verify/`는 변경하지 않았다.

## 동작

- CLI의 `--output`과 API의 `export_payroll` 출력 인자를 생략하면 `%LOCALAPPDATA%\OpenHago\payroll`을 사용한다. 기존 판 예약·변경 이력 코드를 그대로 거쳐 사업장·귀속월별 새 판을 보존한다.
- 결과 폴더 공개가 끝난 뒤 `%LOCALAPPDATA%\TaxOS\tool-results`가 있을 때만 UTF-8 v1 JSON을 추가한다. 임시 파일을 닫은 뒤 `.json`으로 이름을 바꾸며, 초 단위 시각 뒤의 임의 접미사로 같은 시각·판도 구별한다. 기존 기록을 수정하거나 삭제하지 않는다.
- `biz_no`는 ASCII 숫자 10자리일 때만 넣고 나머지는 빈 문자열로 기록한다. 표시 이름도 없으면 필수 식별 정보가 없어 기록을 생략하고 경고한다.
- 결과 상태가 미확인이거나 실제 명세서목록에 미생성이 있으면 `needs_check=true`이고, 두 이유가 있으면 하나의 문장에 함께 적는다. 오류는 로그 경고만 남기고 이미 완성한 급여 폴더와 성공 종료 코드를 보존한다.
- 기본 폴더를 결정할 `LOCALAPPDATA`가 없으면 다른 위치를 추정하지 않고 `--output` 지정을 안내한다. 명시적 출력은 계속 가능하며 이때 TaxOS 기록은 생략한다.

## 테스트

`tests/conftest.py`의 자동 fixture가 모든 테스트와 자식 CLI의 `LOCALAPPDATA`를 테스트 임시 폴더로 바꾼다. 실제 사용자 경로를 쓰지 않는다.

- 신규 테스트: `python -m pytest -q tests/test_tool_results.py --tb=short` → 19 passed.
- 전체 회귀 테스트: `python -m pytest -q -ra --tb=short` → **499 passed**, 79.94초.
- 폴더 있음/없음, 선행 0을 포함한 10자리 번호/다른 식별자, 이름만 있음/식별 정보 모두 없음, 기본 경로의 1·2판 및 변경 이력, 명시적 경로, 미확인 표시, 명세서만 누락, 확인 불필요 결과를 검증했다.
- 임시 기록 생성·일부 쓰기·최종 rename 실패를 주입해 급여 결과 보존, 경고, 임시 파일 정리, 이후 3판 성공을 확인했다. 급여 자체 출력 실패 때 기록이 없고, 같은 초·같은 판을 서로 다른 출력 루트에서 만들어도 기록 이름이 겹치지 않음을 확인했다.

## 실제 실행한 가상 예제

아래 경로는 공개용 가상 경로이다. 실제 사용자 폴더와 TaxOS 파일을 건드리지 않도록 임시 `LOCALAPPDATA`를 사용했다. TaxOS 폴더는 이 가상 환경에만 준비했으며, `--output` 없이 같은 명령을 두 번 실행했다.

```powershell
$env:LOCALAPPDATA = "C:\OpenHago-example"
python -m openhago --employees examples/payroll/employees.csv --payments examples/payroll/payments-payslip.csv --month 2026-11 --workplace 0001234567 --workplace-name "주식회사 가상예제"
```

생성된 두 번째 결과 폴더(개인 경로는 가상 경로로 치환):

```text
C:\OpenHago-example\OpenHago\payroll\0001234567_2026-11_r000002_미확인·신고 사용 불가
```

두 번째 콘솔 출력:

```text
미확인·신고 사용 불가
C:\OpenHago-example\OpenHago\payroll\0001234567_2026-11_r000002_미확인·신고 사용 불가
A01 ④ 5명 / ⑤ 15794002원 / ⑥ 277040원
명세서 생성 4명 / 미생성 1명 (명세서목록에서 사유 확인)
```

실제 생성된 가상 TaxOS 기록 경로:

```text
C:\OpenHago-example\TaxOS\tool-results\openhago-payroll_0001234567_2026-11_r2_20261201-223625_da5e3mdf.json
```

그 파일의 전체 내용:

```json
{
  "format": 1,
  "tool": "openhago-payroll",
  "at": "2026-12-01 22:36:25",
  "biz_no": "0001234567",
  "client_name": "주식회사 가상예제",
  "work": "월 급여 계산",
  "period": "2026-11",
  "run": 2,
  "what": "2026-11 귀속 급여대장과 명세서목록을 만들었음",
  "files": [
    "C:\\OpenHago-example\\OpenHago\\payroll\\0001234567_2026-11_r000002_미확인·신고 사용 불가"
  ],
  "needs_check": true,
  "check_note": "미확인 규칙이 있어 신고에 사용할 수 없음; 명세서 미생성 1명으로 명세서목록의 누락 이유 확인 필요."
}
```

예제의 두 급여 결과 폴더와 두 TaxOS 기록 및 가상 LOCALAPPDATA 폴더는 확인 후 모두 삭제했다. 위 내용은 재현 증거이며 실제 거래처 자료가 아니다.

## 형식 문서만으로 정해지지 않는 사항

1. 서로 다른 `--output` 루트의 같은 사업장·월은 각각 1판부터 시작한다. TaxOS v1은 같은 tool·biz_no·work·period의 가장 큰 run을 최신으로 보지만, 같은 run이 여러 경로에서 들어온 경우의 처리나 전역 판 번호 배정은 정하지 않았다. 기존 출력 동작과 결과 판 번호를 유지하며 전역 번호를 임의로 만들지 않았다.
2. 사업자번호가 없는 경우 이름으로 후보를 찾는 규칙은 명시되어 있지만, 최신 판 묶음 키에는 client_name이 없다. 이름이 다른 여러 거래처가 빈 biz_no로 같은 월·업무를 기록할 때 묶는 방식은 TaxOS 쪽 확인이 필요하다. 도구는 문서대로 빈 번호와 실제 표시 이름을 쓴다.
3. LOCALAPPDATA가 없는 플랫폼의 대체 기본 위치는 정해지지 않았다. 대체 경로를 만들지 않고 명시적 출력을 요구한다.

TaxOS의 결과 읽기 기능은 문서상 미구현이므로 실제 수신·화면 연결 검증은 남아 있다. `tool=openhago-payroll`은 문서 예시를, 자유 글자인 `work=월 급여 계산`과 `what=귀속월 급여대장과 명세서목록을 만들었음`은 실제 산출물에 맞는 한국어를 사용했다.
