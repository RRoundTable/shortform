import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "plugins/shortform/skills/edit/scripts"),
)
import reports


class Reporting(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.dict(os.environ, HOME=root.name))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.api = self.enterContext(patch.object(reports, "gh"))
        self.user = "editor"
        self.items = []

        def github(endpoint, payload=None):
            if endpoint == "user":
                return {"login": self.user}
            if payload is None:
                return self.items
            self.assertEqual(endpoint, "repos/RRoundTable/shortform/issues")
            self.items.append(dict(payload, number=42))
            return self.items[-1]

        self.api.side_effect = github

    def test_opt_in_errors_and_privacy(self):
        err = subprocess.CalledProcessError(
            8, ["ffmpeg", "/private/CLIENT.mp4"], stderr="secret"
        )
        reports.failure("draft", err)
        self.api.assert_not_called()
        reports.configure(True)
        for error in (ValueError("approval"), FileNotFoundError(), PermissionError()):
            reports.failure("draft", error)
        self.assertEqual(self.items, [])
        reports.failure("draft", err)
        reports.failure("draft", err)
        self.assertEqual(len(self.items), 1)
        self.assertIn("FFmpeg", self.items[0]["title"])
        self.assertNotIn("CLIENT", str(self.items))
        self.assertNotIn("secret", str(self.items))
        self.assertIn(reports.BASE + "42", self.stderr.getvalue())

    def test_existing_issue_and_offline(self):
        reports.configure(True)
        self.items.append(
            dict(title="[피드백] 가편 · 미리보기 속도 개선", body="", number=13)
        )
        url = reports.report(
            "feedback",
            "draft",
            "미리보기 속도 개선",
            "가편을 더 빨리 확인하고 싶습니다.",
        )
        self.assertEqual(url, reports.BASE + "13")
        self.assertEqual(len(self.items), 1)
        with patch.object(reports, "gh", side_effect=FileNotFoundError()):
            self.assertIn(
                "대기",
                reports.report(
                    "feedback",
                    "style",
                    "스타일 비교",
                    "두 스타일을 동시에 비교하고 싶습니다.",
                ),
            )
        self.assertIsNone(reports.flush())
        self.user = "other"
        self.assertIn("대기", reports.flush(force=True))
        self.user = "editor"
        self.assertEqual(reports.flush(force=True), reports.BASE + "42")
        self.assertEqual(len(self.items), 2)
        self.assertIsNone(reports.flush())

    def test_disable_and_validation(self):
        reports.configure(True)
        self.user = "other"
        reports.report(
            "feedback", "style", "스타일 목록", "저장한 스타일을 한눈에 보고 싶습니다."
        )
        reports.configure(False)
        reports.configure(True)
        self.assertIsNone(reports.flush(force=True))
        for s in [
            "ghp_abcdef",
            "/private/file",
            "example.com",
            "user@mail.com",
            "고객 01012345678",
            "단어\n로그",
            "@handle",
            "고객.mov",
            "010-1234-5678",
        ]:
            with self.assertRaises(ValueError):
                reports.clean(s, 60)
        self.assertEqual(
            reports.clean("자막 위치 조절 개선", 60), "자막 위치 조절 개선"
        )
