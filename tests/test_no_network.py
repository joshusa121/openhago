"""공개 약속: 프로그램은 네트워크를 쓰지 않는다. 사용자 정보 수집·업데이트 확인·통계 없음.

1. openhago 패키지 소스가 네트워크 모듈을 가져오면 실패한다.
2. 소켓 생성을 막은 프로세스에서 예제 계산 전체를 돌려 통과해야 한다.
"""
import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "openhago"

# 모듈 이름(하위 모듈 포함)으로 막는다. urllib.parse 같은 순수 문자열 도구는 허용한다.
BANNED = {
    "socket", "_socket", "ssl", "http", "urllib.request", "urllib.response", "urllib.robotparser", "urllib3",
    "requests", "httpx", "aiohttp", "websocket", "websockets", "ftplib", "smtplib", "poplib", "imaplib",
    "telnetlib", "nntplib", "xmlrpc", "socketserver", "asyncore", "asynchat", "paramiko", "pycurl",
    "grpc", "webbrowser", "wsgiref", "email.mime",
}


def banned(name):
    return any(name == b or name.startswith(b + ".") for b in BANNED)


def imports_in(source):
    """import 문과 상수 문자열 동적 import를 모두 모은다."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [(a.name, node.lineno) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = ("." * node.level) + (node.module or "")
            if node.level == 0:
                found.append((base, node.lineno))
                found += [(f"{base}.{a.name}", node.lineno) for a in node.names]
        elif isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None)
            if name in ("__import__", "import_module") and node.args \
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                found.append((node.args[0].value, node.lineno))
    return found


def test_package_imports_no_network_modules():
    sources = sorted(PACKAGE.rglob("*.py"))
    assert sources, "openhago 소스를 찾지 못함"
    problems = [f"{p.relative_to(ROOT).as_posix()}:{line} {name}"
                for p in sources for name, line in imports_in(p.read_text(encoding="utf-8")) if banned(name)]
    assert not problems, "네트워크 모듈 import 금지:\n" + "\n".join(problems)


@pytest.mark.parametrize("code, expected", [
    ("import socket", True), ("import http.client", True), ("from urllib import request", True),
    ("import urllib.request as r", True), ("from urllib.request import urlopen", True),
    ("import requests", True), ("import httpx", True), ("__import__('socket')", True),
    ("import importlib\nimportlib.import_module('ssl')", True),
    ("import urllib.parse", False), ("from urllib.parse import quote", False), ("import json", False),
])
def test_detector_catches_known_cases(code, expected):
    assert any(banned(n) for n, _ in imports_in(code)) is expected


BLOCKED_RUN = r'''
import socket, sys

class Blocked(OSError):
    pass

def refuse(*a, **k):
    raise Blocked("네트워크 사용 금지 시험: 소켓 생성 시도")

class NoSocket(socket.socket):
    def __init__(self, *a, **k):
        refuse()

socket.socket = NoSocket
socket.create_connection = refuse
socket.getaddrinfo = refuse
socket.gethostbyname = refuse
socket.socketpair = refuse
import _socket
_socket.socket = NoSocket

# 막혔는지 먼저 확인한다.
try:
    socket.socket()
except Blocked:
    pass
else:
    sys.exit("소켓 차단 실패")

from openhago.__main__ import main
runs = [
    ["--employees", "examples/payroll/employees.csv", "--payments", "examples/payroll/payments.csv",
     "--month", "2026-11", "--workplace-name", "주식회사 가상예제", "--output", sys.argv[1] + "/a"],
    ["--employees", "examples/payroll/employees.csv", "--payments", "examples/payroll/payments-payslip.csv",
     "--month", "2026-11", "--workplace", "demo", "--workplace-name", "주식회사 가상예제", "--output", sys.argv[1] + "/b"],
    ["--employees", "examples/payroll/official-comparison/employees.csv",
     "--payments", "examples/payroll/official-comparison/payments.csv",
     "--month", "2026-11", "--workplace-name", "주식회사 가상예제", "--output", sys.argv[1] + "/c"],
]
for argv in runs:
    code = main(argv)
    if code != 0:
        sys.exit(f"예제 실행 실패 {argv[-1]}: {code}")
print("OK", len(runs))
'''


def test_examples_run_with_sockets_blocked(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8",
           "LOCALAPPDATA": str(tmp_path / "local")}  # 기본 결과 폴더·TaxOS 폴더도 임시로 격리
    result = subprocess.run([sys.executable, "-c", BLOCKED_RUN, str(tmp_path)], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK 3" in result.stdout
