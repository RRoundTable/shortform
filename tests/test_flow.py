import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/shortform/skills/edit/scripts/edit.py"
)


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="숏폼 project's ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "edit.json"
        self.src = self.root / "원본 영상.mp4"

    def make(self, audio=True):
        args = [FF, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30"]
        if audio:
            args += ["-f", "lavfi", "-i", "sine=frequency=350"]
        subprocess.run(args + ["-t", "3", "-c:v", "libx264", str(self.src)], check=True)
        self.cli("init", self.src)
        self.p = json.loads(self.plan.read_text())
        self.p.update(
            cuts=[dict(start=0, end=1, x=0.2), dict(start=1, end=2, x=0.7)],
            captions=[dict(start=0.3, end=1.6, text="안녕하세요\n가편 확인")],
        )
        self.save()

    def save(self):
        self.plan.write_text(json.dumps(self.p))

    def cli(self, *args, fail=False):
        r = subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=self.root,
            env={**os.environ, "HOME": str(self.root)},
            capture_output=True,
            text=True,
        )
        if fail:
            self.assertNotEqual(r.returncode, 0, r.stdout)
        else:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip().splitlines()

    def check_video(self, path, size, duration):
        r = subprocess.run(
            [FF, "-hide_banner", "-i", path, "-f", "null", "-"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn(size, r.stderr)
        self.assertIn("Audio: aac", r.stderr)
        self.assertIn("Duration: 00:00:" + duration, r.stderr)

    def test_english_and_bilingual(self):
        self.make()
        source = self.root / "English subtitles.srt"
        source.write_text(
            "\ufeff1\r\n00:00:00,200 --> 00:00:01,200\r\nHello!\r\n\r\n2\r\n00:00:01,500 --> 00:00:02,000\r\nSecond line.\r\n",
            encoding="utf-8",
        )
        self.p["cuts"].reverse()
        self.save()
        cues = json.loads("\n".join(self.cli("srt", source)))
        self.assertEqual(
            [(c["start"], c["end"], c["text"]) for c in cues],
            [(0, 0.2, "Hello!"), (0.5, 1, "Second line."), (1.2, 2, "Hello!")],
        )
        self.p["captions"] = cues
        self.save()
        video, _ = self.cli("draft")
        self.check_video(video, "540x960", "02.0")
        cues[0].update(text="안녕!", en="Hello!")
        self.save()
        both, _ = self.cli("draft")
        self.assertNotEqual(video, both)
        self.check_video(both, "540x960", "02.0")
        cues[0]["en"] = " "
        self.save()
        self.cli("draft", fail=True)
        source.write_text("bad timecode")
        self.cli("srt", source, fail=True)

    def test_approval_and_cache(self):
        self.make()
        self.cli("review", fail=True)
        self.cli("export", fail=True)
        self.cli("init", self.src, fail=True)
        video, old = self.cli("draft")
        self.check_video(video, "540x960", "02.0")
        clips = list((self.root / "cache").glob("*.mkv"))
        self.assertEqual(len(clips), 2)
        stamps = [p.stat().st_mtime_ns for p in clips]
        self.p["cuts"][0]["x"] = 0.4
        self.save()
        self.cli("approve", old, fail=True)
        _, new = self.cli("draft")
        self.assertEqual(len(list((self.root / "cache").glob("*.mkv"))), 3)
        self.assertEqual(stamps, [p.stat().st_mtime_ns for p in clips])
        self.cli("approve", old, fail=True)
        self.cli("approve", new)
        self.cli("export", fail=True)
        self.p["style"]["color"] = "FFAA00"
        self.save()
        sample = self.cli("sample", "0.5", "--length", "1")[0]
        self.check_video(sample, "540x960", "01.0")
        _, review = self.cli("review")
        self.cli("export", fail=True)
        self.cli("approve", review)
        out = self.cli("export")[0]
        self.check_video(out, "1080x1920", "02.0")
        self.p["captions"][0]["text"] = "수정"
        self.save()
        self.cli("export", fail=True)
        self.cli("restore", old)
        self.cli("review", fail=True)
        self.cli("export", fail=True)
        self.assertIn(old, self.cli("status"))
        self.src.touch()
        self.cli("draft", fail=True)

    def test_no_audio_and_bounds(self):
        self.make(False)
        video, _ = self.cli("draft")
        self.check_video(video, "540x960", "02.0")
        self.p["cuts"][0]["end"] = 9
        self.save()
        self.cli("draft", fail=True)


if __name__ == "__main__":
    unittest.main()
