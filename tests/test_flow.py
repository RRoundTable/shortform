import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote, urlparse

import imageio_ffmpeg
import opentimelineio as otio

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

    def make(self, audio=True, fps="30", channels=1):
        args = [
            FF,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=640x360:rate={fps}",
        ]
        if audio:
            args += ["-f", "lavfi", "-i", "sine=frequency=350", "-ac", str(channels)]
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

    def assess(self, version, result="ready", mode="frames", fail=False):
        return self.cli(
            "assess",
            version,
            "--mode",
            mode,
            "--result",
            result,
            "--note",
            "테스트 검토 기록",
            fail=fail,
        )

    def approve(self, version):
        self.assess(version)
        self.cli("approve", version)

    def inspection(self):
        return json.loads("\n".join(self.cli("inspect")))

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

    def test_review_loop(self):
        self.make()
        self.p["captions"] = [
            dict(start=0.4, end=0.8, text="첫 번째", en="First", y=0.90)
        ]
        self.save()
        _, first = self.cli("draft")
        self.cli("approve", first, fail=True)
        info = self.inspection()
        self.assertIsNone(info["assessment"])
        self.assertEqual(info["windows"], [[0, 2]])
        self.assertTrue(any("하단" in w for w in info["warnings"]))
        self.assertIsNotNone(info["audio"]["peak_dbfs"])
        self.assertTrue((Path(info["folder"]) / info["pages"][0]["image"]).exists())
        times = info["pages"][0]["times"]
        self.assertTrue(any(0.85 < t < 1 for t in times))
        self.assertTrue(any(1 < t < 1.15 for t in times))
        self.assertTrue(
            all(Path(f).exists() for f in self.cli("inspect", "--at", ".65"))
        )
        self.assess(first, "fix")
        self.cli("approve", first, fail=True)
        self.p["captions"][0]["y"] = 0.72
        self.save()
        self.cli("draft", fail=True)
        _, second = self.cli("draft", "--fix")
        self.assess(first, fail=True)
        info = self.inspection()
        self.assertEqual(info["fixes"], 1)
        self.assertEqual(info["windows"], [[0.15, 1.05]])
        self.assertFalse(any("하단" in w for w in info["warnings"]))
        self.assess(second, "fix")
        self.p["captions"][0]["y"] = 0.68
        self.save()
        _, third = self.cli("draft", "--fix")
        self.assertEqual(self.inspection()["fixes"], 2)
        self.assess(third, "fix", fail=True)
        self.assess(third, "attention")
        self.cli("approve", third)
        _, review = self.cli("review")
        self.assertEqual(self.inspection()["windows"], [[0, 2]])
        self.cli("approve", review, fail=True)
        self.assess(review, "ready", "manual", fail=True)
        self.assess(review, "attention", "manual")
        self.cli("approve", review)
        (self.root / "versions" / review / "preview.mp4").write_bytes(b"changed")
        self.cli("export", fail=True)
        self.cli("premiere", fail=True)

    def test_transcript_and_overlap(self):
        self.make()
        stamp = json.loads((self.root / "status.json").read_text())["stamp"]
        data = {
            "meta": {"stamp": stamp},
            "segments": [{"words": [{"start": 0.8, "end": 1.2}]}],
        }
        (self.root / "transcript.json").write_text(json.dumps(data))
        self.p["captions"] = [
            dict(start=0.05, end=0.35, text="A"),
            dict(start=0.3, end=0.51, text="B"),
        ]
        self.save()
        self.cli("draft")
        info = self.inspection()
        self.assertTrue(any("겹칩니다" in w for w in info["warnings"]))
        self.assertTrue(any("단어 중간" in w for w in info["warnings"]))
        self.assertTrue(any("싱크" in w for w in info["warnings"]))

    def test_premiere_handoff(self):
        self.make(fps="30000/1001", channels=2)
        self.p["cuts"].reverse()
        self.p["captions"][0].update(text="안녕하세요", en="Hello!")
        self.save()
        _, v = self.cli("draft")
        self.cli("premiere", "--rough", fail=True)
        self.approve(v)
        self.cli("premiere", fail=True)
        folder = Path(self.cli("premiere", "--rough")[0])
        self.assertFalse((folder / "Media").exists())
        self.assertEqual(
            ET.parse(folder / "timeline.xml").findtext(".//pathurl"),
            self.src.resolve().as_uri().replace("file:///", "file://localhost/"),
        )
        self.cli("export", fail=True)
        preview, v = self.cli("review")
        self.cli("premiere", fail=True)
        self.cli("premiere", "--rough", fail=True)
        self.approve(v)
        folder = Path(self.cli("premiere", "--copy-media")[0])
        self.assertEqual(
            (folder / "preview.mp4").read_bytes(), Path(preview).read_bytes()
        )
        self.assertEqual(
            (folder / "Media" / self.src.name).read_bytes(), self.src.read_bytes()
        )
        xml = folder / "timeline.xml"
        tree = ET.parse(xml)
        self.assertEqual(tree.findtext("sequence/rate/ntsc"), "TRUE")
        self.assertEqual(tree.findtext("sequence/duration"), "60")
        self.assertEqual(
            tree.findtext(".//video/format/samplecharacteristics/height"), "1920"
        )
        self.assertEqual(
            Path(unquote(urlparse(tree.findtext(".//pathurl")).path)),
            folder / "Media" / self.src.name,
        )
        clips = tree.findall(".//clipitem")
        self.assertEqual(len(clips), 6)
        for i, c in enumerate(clips):
            self.assertEqual(
                {n.text for n in c.findall("link/linkclipref")},
                {k.get("id") for k in clips[i % 2 :: 2]},
            )
        timeline = otio.adapters.read_from_file(str(xml), adapter_name="fcp_xml")
        self.assertEqual(len(timeline.tracks[0]), 2)
        self.assertEqual(
            [c.source_range.start_time.value for c in timeline.tracks[0]], [30, 0]
        )
        self.assertEqual(
            [c.source_range.duration.value for c in timeline.tracks[0]], [30, 30]
        )
        for name, text in [
            ("ko", "안녕하세요"),
            ("en", "Hello!"),
            ("ko-en", "안녕하세요\nHello!"),
        ]:
            self.assertEqual(
                (folder / "Captions" / f"{name}.srt").read_text(encoding="utf-8-sig"),
                f"1\n00:00:00,300 --> 00:00:01,600\n{text}\n\n",
            )
        self.assertIn("Skydive", (folder / "START-HERE.txt").read_text())
        self.p["captions"][0]["en"] = "Changed"
        self.save()
        self.cli("premiere", fail=True)

    def test_silent_premiere_without_captions(self):
        self.make(False, fps="25")
        self.p["captions"] = []
        self.save()
        _, v = self.cli("draft")
        self.approve(v)
        folder = Path(self.cli("premiere", "--rough")[0])
        self.assertFalse((folder / "Captions").exists())
        tree = ET.parse(folder / "timeline.xml")
        self.assertEqual(tree.findall(".//audio"), [])
        self.assertEqual(tree.findtext("sequence/duration"), "50")
        self.assertNotEqual(folder, Path(self.cli("premiere", "--rough")[0]))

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
        self.approve(new)
        self.cli("export", fail=True)
        self.p["style"]["color"] = "FFAA00"
        self.save()
        sample = self.cli("sample", "0.5", "--length", "1")[0]
        self.check_video(sample, "540x960", "01.0")
        _, review = self.cli("review")
        self.cli("export", fail=True)
        self.approve(review)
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
