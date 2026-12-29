"""Evidence from the rendered MP4. Only the host model can record a visual judgment."""

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

import av
from PIL import Image, ImageDraw, ImageFont

MAX_FIXES = 2


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def boundaries(plan):
    points = [0.0]
    for cut in plan["cuts"]:
        points.append(round(points[-1] + cut["end"] - cut["start"], 6))
    return points


def changes(plan, old):
    """Only reuse visually reviewed intervals from the same stage."""
    edges = boundaries(plan)
    end = edges[-1]
    if not old or plan["gain"] != old["gain"] or plan["style"] != old["style"]:
        return [(0, end)]
    before = boundaries(old)
    diffs = []
    for i, c in enumerate(plan["cuts"]):
        if i >= len(old["cuts"]) or before[i] != edges[i] or old["cuts"][i] != c:
            diffs.append((edges[i], edges[i + 1]))
    if end != before[-1]:
        diffs.append((end - 0.25, end))
    for a, b in ((plan, old), (old, plan)):
        for cap in a["captions"]:
            if cap not in b["captions"]:
                diffs.append((cap["start"], cap["end"]))
    merged = []
    for a, b in sorted(diffs):
        a, b = max(0, round(a - 0.25, 6)), min(end, round(b + 0.25, 6))
        if a >= b:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged or [(0, end)]


def targets(plan, windows, stage):
    edges = boundaries(plan)
    total = edges[-1]
    moments = [0, 0.5, 1.5, 2.9, total - 0.05]
    moments.extend(t for edge in edges[1:-1] for t in (edge - 0.08, edge + 0.08))
    moments.extend((c["start"] + c["end"]) / 2 for c in plan["captions"])
    moments.extend(range(0, math.ceil(total), 2 if stage == "review" else 5))
    moments.extend(t for a, b in windows for t in (a, (a + b) / 2, b - 0.05))
    selected = set()
    for t in moments:
        if any(a <= t < b for a, b in windows):
            selected.add(round(t, 4))
    return sorted(selected)


def frames(path, times):
    """Seek past untouched spans. Use actual presentation timestamps, not frame indexes."""
    with av.open(str(path)) as movie:
        stream = movie.streams.video[0]
        it = movie.decode(stream)
        current = None
        for t in times:
            if t - (current.time if current else 0) > 2:
                movie.seek(int(t / stream.time_base), stream=stream)
                it = movie.decode(stream)
            last = current
            while current is None or current.time < t - 0.0001:
                frame = next(it, None)
                if frame is None:
                    break
                last, current = current, frame
            if current is None:
                raise ValueError("시안의 영상 프레임을 읽을 수 없습니다.")
            best = (
                last
                if last is not None and abs(last.time - t) < abs(current.time - t)
                else current
            )
            yield best


def sheets(path, folder, times):
    folder.mkdir(exist_ok=True, parents=True)
    font = ImageFont.load_default(size=16)
    pages = []

    def save_page(page):
        count = len(pages[-1]["times"])
        page.crop((0, 0, min(3, count) * 278, math.ceil(count / 3) * 514)).save(
            folder / pages[-1]["image"], quality=90
        )

    timestamp = None
    page = None
    for frame in frames(path, times):
        if frame.time == timestamp:
            continue
        timestamp = frame.time
        if page is None or len(pages[-1]["times"]) == 9:
            if page is not None:
                save_page(page)
            pages.append({"image": f"frames-{len(pages) + 1:02}.jpg", "times": []})
            page = Image.new("RGB", (834, 1542), "#14181f")
            draw = ImageDraw.Draw(page)

        index = len(pages[-1]["times"])
        x, y = (index % 3) * 278, (index // 3) * 514
        page.paste(
            frame.to_image().resize((270, 480), Image.Resampling.LANCZOS),
            (x + 4, y + 4),
        )
        draw.text(
            (x + 10, y + 489),
            f"{int(timestamp // 60):02}:{timestamp % 60:06.3f}",
            fill="white",
            font=font,
        )
        pages[-1]["times"].append(round(timestamp, 4))
    if page is None:
        raise ValueError("검토할 이미지가 없습니다.")
    save_page(page)
    return pages


def audio_check(ff, path):
    result = subprocess.run(
        [
            ff,
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vn",
            "-af",
            "silencedetect=noise=-45dB:d=0.5,volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
    )
    peak = re.search(r"max_volume: ([-.\d]+) dB", result.stderr)
    silent = re.findall(
        r"silence_start: ([-.\d]+).*?silence_end: ([-.\d]+)", result.stderr, re.S
    )
    return {
        "peak_dbfs": float(peak[1]) if peak else None,
        "silences": [[float(a), float(b)] for a, b in silent],
    }


def warnings(plan, state, audio, length):
    findings = []
    if abs(length - boundaries(plan)[-1]) > 0.08:
        findings.append("시안 길이와 편집안 길이가 80ms 이상 다릅니다.")
    if audio and audio["peak_dbfs"] is not None and audio["peak_dbfs"] >= -0.1:
        findings.append("원음 피크가 0 dBFS에 가깝습니다. 왜곡 여부를 확인하세요.")
    if audio and any(b - a >= length - 0.1 for a, b in audio["silences"]):
        findings.append("시안 전체가 무음에 가깝습니다.")
    prev = 0
    for c in sorted(plan["captions"], key=lambda c: c["start"]):
        if c["start"] < prev - 0.001:
            findings.append(f"{c['start']:.3f}s 자막 시간이 겹칩니다.")
        prev = max(prev, c["end"])
        y = c.get("y", plan["style"]["y"])
        lines = len(c["text"].splitlines()) + len(c.get("en", "").splitlines())
        half = lines * plan["style"]["size"] * 0.6 / 1920
        if y - half < 0.10 or y + half > 0.80:
            findings.append(
                f"{c['start']:.3f}s 자막이 화면 가장자리나 하단 UI에 가까울 수 있습니다."
            )
        if c["end"] - c["start"] < 0.3:
            findings.append(f"{c['start']:.3f}s 자막이 0.3초보다 짧습니다.")
    transcript = Path("transcript.json")
    if transcript.exists():
        try:
            data = json.loads(transcript.read_text(encoding="utf-8"))
            if data["meta"]["stamp"] != state["stamp"]:
                return findings
            words = [
                (w["start"], w["end"])
                for seg in data["segments"]
                for w in (seg.get("words") or [])
            ]
            speech = []
            for t, c in zip(boundaries(plan), plan["cuts"]):
                a, b = c["start"], c["end"]
                for edge in (a, b):
                    if any(left + 0.04 < edge < right - 0.04 for left, right in words):
                        findings.append(
                            f"{t + edge - a:.3f}s 컷이 전사 단어 중간에 있습니다. 발화를 확인하세요."
                        )
                speech.extend(
                    (t + max(a, left) - a, t + min(b, right) - a)
                    for left, right in words
                    if left < b and right > a
                )
            for c in plan["captions"]:
                if words and not any(
                    a < c["end"] + 0.15 and b > c["start"] - 0.15 for a, b in speech
                ):
                    findings.append(
                        f"{c['start']:.3f}s 자막과 겹치는 전사 단어가 없습니다. 싱크를 확인하세요."
                    )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            findings.append("전사문을 읽지 못해 단어 시각 대조를 생략했습니다.")
    return findings


def prepare(ff, preview, plan, state, stage, previous=None):
    folder = preview.parent / "inspection"
    windows = changes(plan, previous)
    with av.open(str(preview)) as movie:
        video = movie.streams.video[0]
        length = round(float(video.duration * video.time_base), 4)
        size = [video.width, video.height]
    audio = audio_check(ff, preview) if state["audio"] else None
    return {
        "preview_sha256": digest(preview),
        "duration": length,
        "size": size,
        "windows": windows,
        "pages": sheets(preview, folder, targets(plan, windows, stage)),
        "audio": audio,
        "warnings": warnings(plan, state, audio, length),
    }


def detail(ff, preview, at):
    with av.open(str(preview)) as movie:
        end = movie.duration / av.time_base
    if not 0 <= at < end:
        raise ValueError("시안 범위 안의 초를 입력하세요.")
    folder = preview.parent / "inspection"
    folder.mkdir(exist_ok=True)
    stem = folder / f"at-{at:.3f}s"
    still = Path(str(stem) + ".jpg")
    excerpt = Path(str(stem) + ".mp4")
    next(frames(preview, [at])).to_image().save(still, quality=96)
    subprocess.run(
        [
            ff,
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            str(max(0, at - 1)),
            "-i",
            str(preview),
            "-t",
            str(min(end, at + 1) - max(0, at - 1)),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(excerpt),
        ],
        check=True,
    )
    print(still.resolve())
    print(excerpt.resolve())
