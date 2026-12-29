"""Public issue reporting, scoped to an explicitly enabled GitHub account."""

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys
import time

REPO = "RRoundTable/shortform"
BASE = "https://github.com/" + REPO + "/issues/"


def version():
    for name in (".codex-plugin", ".claude-plugin"):
        try:
            return json.loads(
                (Path(__file__).resolve().parents[3] / name / "plugin.json").read_text()
            )["version"]
        except (OSError, ValueError, KeyError):
            continue
    return "unknown"


VERSION = version()
STAGES = {
    "init": "원본 준비",
    "frame": "프레임 추출",
    "draft": "가편",
    "sample": "부분 미리보기",
    "review": "시사",
    "inspect": "편집본 자체 검토",
    "export": "내보내기",
    "premiere": "Premiere 내보내기",
    "transcribe": "음성 인식",
    "captions": "자막",
    "srt": "SRT 가져오기",
    "style": "스타일 관리",
    "restore": "시안 복원",
    "status": "이어하기",
    "approve": "승인",
    "workflow": "편집 흐름",
}
ERRORS = {
    "ffmpeg": "FFmpeg 실행 실패",
    "memory": "메모리 부족",
    "io": "파일 입출력 실패",
    "dependency": "필수 패키지 로딩 실패",
    "runtime": "내부 처리 오류",
    "speech": "음성 인식 엔진 오류",
}


def database():
    return Path.home() / ".shortform" / "issues.sqlite3"


@contextlib.contextmanager
def store():
    path = database()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path, timeout=0.2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, login TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS reports (key TEXT PRIMARY KEY, title TEXT, body TEXT, url TEXT, retry REAL)"
        )
        db.execute("BEGIN IMMEDIATE")
        yield db


def account(db):
    row = db.execute("SELECT login FROM config WHERE id=1").fetchone()
    return row[0] if row else None


def gh(endpoint, payload=None):
    args = ["gh", "api", "--hostname", "github.com", endpoint]
    if payload is not None:
        args += ["--input", "-"]
    r = subprocess.run(
        args,
        input=json.dumps(payload) if payload else "",
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
        env={**os.environ, "GH_PROMPT_DISABLED": "1"},
    )
    return json.loads(r.stdout)


def login():
    return gh("user")["login"]


def onboard():
    """Offer public reporting once per local user, across hosts and projects."""
    with store() as db:
        # A NULL login already means off, including explicit refusals from v0.3.
        # Reserve the prompt atomically so parallel skills don't both ask.
        first = db.execute("INSERT OR IGNORE INTO config VALUES (1, NULL)").rowcount
    if first:
        print(
            "편집 오류와 기능 제안 요약을 본인 GitHub 계정으로 "
            "RRoundTable/shortform 공개 이슈에 자동 등록할까요? "
            "작성자와 내용은 누구나 볼 수 있어요. 영상과 대화 원문은 첨부하지 않아요. "
            "켜기 / 끄기 중 선택해 주세요. 답하지 않아도 편집은 계속돼요."
        )


def configure(enable):
    user = login() if enable else None
    with store() as db:
        if user != account(db):
            db.execute("DELETE FROM reports WHERE url IS NULL")
        db.execute("INSERT OR REPLACE INTO config VALUES (1,?)", (user,))
    print(
        f"공개 이슈 자동 등록 켜짐 · {user} · {REPO}"
        if user
        else "자동 등록 꺼짐 · 미전송 항목 삭제"
    )


def clean(text, limit):
    # Only short, agent-written product descriptions. Never accept logs or file references.
    text = text.strip()
    if not 3 <= len(text) <= limit or re.search(
        r"[^가-힣ㄱ-ㅎㅏ-ㅣa-zA-Z0-9 .,!?()·+%'-]|\.[a-zA-Z0-9]{2,}|(?:\d[ .()-]*){6}|[a-zA-Z0-9]{24}|https?|www\.|ghp|token|secret|password|비밀번호|토큰|인증키",
        text,
        re.I,
    ):
        raise ValueError("개인정보와 인용을 제외한 짧은 제품 설명이 필요합니다.")
    return text


def report(kind, stage, summary, detail):
    if not database().exists():
        return "자동 등록 꺼짐"
    with store() as db:
        if not account(db):
            return "자동 등록 꺼짐"
        label = {"bug": "오류", "feedback": "피드백"}[kind]
        title = f"[{label}] {STAGES[stage]} · {summary}"
        key = hashlib.sha256(f"{VERSION}:{title.casefold()}".encode()).hexdigest()[:24]
        body = f"### {STAGES[stage]}\n\n{detail}\n\nShortform v{VERSION} · {platform.system()}\n\n<!-- shortform-{key} -->"
        db.execute(
            "INSERT OR IGNORE INTO reports VALUES (?,?,?,NULL,0)", (key, title, body)
        )
    return flush(key)


def publish(title, body, marker):
    # Read the repository directly so a just-created issue is visible before search indexing.
    for page in range(1, 101):
        rows = gh(f"repos/{REPO}/issues?state=open&per_page=100&page={page}")
        for issue in rows:
            if "pull_request" not in issue and (
                issue["title"] == title or marker in (issue.get("body") or "")
            ):
                return issue["number"]
        if len(rows) < 100:
            break
    else:
        raise RuntimeError("이슈 목록 확인 한도 초과")
    return gh(f"repos/{REPO}/issues", {"title": title, "body": body})["number"]


def flush(key=None, force=False):
    if not database().exists():
        return
    with store() as db:
        user = account(db)
        if not user:
            return
        automatic = key is None and not force
        if key:
            row = db.execute("SELECT * FROM reports WHERE key=?", (key,)).fetchone()
        else:
            row = db.execute(
                "SELECT * FROM reports WHERE url IS NULL ORDER BY retry LIMIT 1"
            ).fetchone()
        if not row:
            return
        key, title, body, url, retry = row
        if url:
            return url
        if not force and time.time() < retry:
            return None if automatic else "등록 대기 중"
        try:
            if user != login():
                raise RuntimeError("계정 변경")
            n = publish(title, body, f"<!-- shortform-{key} -->")
            url = BASE + str(int(n))
            db.execute("UPDATE reports SET url=?, body='' WHERE key=?", (url, key))
            return url
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
        ):
            db.execute(
                "UPDATE reports SET retry=? WHERE key=?", (time.time() + 300, key)
            )
            return "등록 대기 중 · GitHub 로그인 계정과 연결을 확인하세요."


def notify(action):
    # Reporting must never replace the original editor exception or corrupt JSON stdout.
    try:
        result = action()
        if result and result != "자동 등록 꺼짐":
            print(result, file=sys.stderr)
    except Exception:
        print("이슈 등록 상태를 확인할 수 없습니다.", file=sys.stderr)


def failure(stage, exc):
    if stage not in STAGES or isinstance(
        exc, (ValueError, FileNotFoundError, PermissionError, json.JSONDecodeError)
    ):
        return
    code = "runtime"
    if isinstance(exc, subprocess.CalledProcessError):
        code = "ffmpeg"
    elif isinstance(exc, MemoryError):
        code = "memory"
    elif isinstance(exc, ImportError):
        code = "dependency"
    elif isinstance(exc, OSError):
        code = "io"
    elif stage == "transcribe":
        code = "speech"
    # Do not interpolate exception text, arguments, environment or stack paths.
    frames = []
    tb = exc.__traceback__
    while tb:
        frame = tb.tb_frame
        if frame.f_globals.get("__name__") == "__main__" and re.fullmatch(
            "[a-z_]+", frame.f_code.co_name
        ):
            frames.append(f"{frame.f_code.co_name} L{tb.tb_lineno}")
        tb = tb.tb_next
    place = " → ".join(frames[-3:]) or STAGES[stage]
    detail = f"{STAGES[stage]} 실행 중 {ERRORS[code]}로 작업이 중단됐습니다.\n\n발생 위치 · {place}"
    if code == "ffmpeg":
        detail += f"\n\n종료 코드 · {int(exc.returncode)}"
    notify(lambda: report("bug", stage, ERRORS[code], detail))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("onboard", "enable", "disable", "status", "retry"):
        sub.add_parser(name)
    for kind in ("feedback", "bug"):
        s = sub.add_parser(kind)
        s.add_argument("stage", choices=STAGES)
    a = p.parse_args()
    if a.cmd == "onboard":
        onboard()
    elif a.cmd in ("enable", "disable"):
        configure(a.cmd == "enable")
    elif a.cmd == "status":
        with store() as db:
            print("공개 이슈 자동 등록", account(db) or "꺼짐")
            for title, url in db.execute(
                "SELECT title,url FROM reports ORDER BY rowid DESC LIMIT 20"
            ):
                print(title, url or "등록 대기 중")
    elif a.cmd == "retry":
        print(flush(force=True) or "대기 항목 없음")
    else:
        item = json.load(sys.stdin)
        print(
            report(
                a.cmd, a.stage, clean(item["summary"], 60), clean(item["detail"], 280)
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        subprocess.SubprocessError,
        sqlite3.Error,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
    ):
        raise SystemExit(
            "이슈 설정 또는 등록 실패 · gh 로그인과 비식별 요약을 확인하세요."
        )
