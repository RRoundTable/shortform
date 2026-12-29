# /// script
# requires-python = ">=3.10"
# dependencies = ["imageio-ffmpeg==0.8.2", "av==16.1.0", "pillow==13.0.0"]
# ///
"""Local single-source vertical editor. Run inside a dedicated project folder."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import inspection
import reports

try:
    import imageio_ffmpeg

    FF = imageio_ffmpeg.get_ffmpeg_exe()
except Exception as exc:
    reports.failure("init", exc)
    raise
PLAN = Path("edit.json")
STATE = Path("status.json")
CACHE = Path("cache")
STYLE = dict(font="Apple SD Gothic Neo", size=70, color="FFFFFF", y=0.69, outline=5)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp-" + uuid.uuid4().hex)
    tmp.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp.replace(p)


def key(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:24]


def identity(path):
    s = Path(path).stat()
    return [s.st_size, s.st_mtime_ns]


def probe(path):
    info = subprocess.run(
        [FF, "-hide_banner", "-i", str(path)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
    require(m and "Video:" in info, "길이를 확인할 수 있는 로컬 영상이 필요합니다.")
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), "Audio:" in info


def init(src):
    require(
        not any(p.exists() for p in [PLAN, STATE, CACHE, Path("versions")]),
        "새 작업 폴더를 사용하세요.",
    )
    source = Path(src).resolve(strict=True)
    duration, audio = probe(source)
    require(duration >= 0.1, "영상이 너무 짧습니다.")
    state = dict(
        source=str(source),
        stamp=identity(source),
        duration=duration,
        audio=audio,
        cut=None,
        final=None,
        latest=None,
    )
    write(
        PLAN,
        dict(
            cuts=[dict(start=0, end=min(duration, 30), x=0.5)],
            captions=[],
            style=STYLE,
            gain=0,
        ),
    )
    write(STATE, state)
    print(json.dumps(state, ensure_ascii=False))


def number(x, lo, hi):
    require(
        type(x) in (int, float) and math.isfinite(x) and lo <= x <= hi,
        f"{lo}~{hi} 범위를 확인하세요. 입력값 {x}",
    )


def validate(plan, state):
    require(
        set(plan) == {"cuts", "captions", "style", "gain"} and plan["cuts"],
        "컷과 편집 설정을 확인하세요.",
    )
    total = 0
    for c in plan["cuts"]:
        require(set(c) == {"start", "end", "x"}, "컷에는 start, end, x가 필요합니다.")
        number(c["start"], 0, state["duration"])
        number(c["end"], c["start"] + 0.09999, state["duration"] + 0.001)
        number(c["x"], 0, 1)
        total += c["end"] - c["start"]
    number(plan["gain"], -48, 12)
    style = plan["style"]
    require(
        set(style) == set(STYLE)
        and re.fullmatch(r"[\w .-]{1,80}", style["font"])
        and re.fullmatch(r"[0-9A-Fa-f]{6}", style["color"]),
        "폰트나 RGB 색상을 확인하세요.",
    )
    number(style["size"], 20, 150)
    number(style["outline"], 0, 15)
    number(style["y"], 0.1, 0.9)
    for cap in plan["captions"]:
        require(
            {"start", "end", "text"} <= set(cap) <= {"start", "end", "text", "y", "en"},
            "자막 필드를 확인하세요.",
        )
        number(cap["start"], 0, total)
        number(cap["end"], cap["start"] + 0.00999, total + 0.001)
        number(cap.get("y", 0.69), 0.1, 0.9)
        require(isinstance(cap["text"], str) and cap["text"].strip(), "빈 자막입니다.")
        if "en" in cap:
            require(
                isinstance(cap["en"], str) and cap["en"].strip(),
                "영어 자막이 비어 있습니다.",
            )
    return total


def clock(t):
    seconds, cs = divmod(round(t * 100), 100)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def escape_text(text):
    plain = text.replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    return r"\N".join(plain.splitlines())


def subtitles(caps, style):
    color = style["color"]
    bgr = color[4:6] + color[2:4] + color[:2]
    lines = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{style["font"]},{style["size"]},&H00{bgr},&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,{style["outline"]},0,5,90,90,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    for cap in caps:
        y = round(cap.get("y", style["y"]) * 1920)
        txt = escape_text(cap["text"])
        if "en" in cap:
            size = round(style["size"] * 0.8)
            txt += r"\N{\fs" + str(size) + "}" + escape_text(cap["en"])
        lines += f"Dialogue: 0,{clock(cap['start'])},{clock(cap['end'])},Default,,0,0,0,,{{\\pos(540,{y})}}{txt}\n"
    return lines


def pieces(plan, start, end):
    offset = 0
    for c in plan["cuts"]:
        stop = offset + c["end"] - c["start"]
        a, b = max(start, offset), min(end, stop)
        if b - a > 0.00001:
            caps = [
                dict(cap, start=max(0, cap["start"] - a), end=min(b, cap["end"]) - a)
                for cap in plan["captions"]
                if min(cap["end"], b) - max(cap["start"], a) >= 0.00999
            ]
            yield (round(c["start"] + a - offset, 6), round(b - a, 6), c["x"], caps)
        offset = stop


def ff(args, cwd=None):
    subprocess.run(
        [FF, "-nostdin", "-loglevel", "error", "-y", *args], cwd=cwd, check=True
    )


def render(state, plan, dest, start=0, end=None, final=False):
    total = validate(plan, state)
    number(start, 0, total - 0.05)
    width = 1080 if final else 540
    height = width * 16 // 9
    CACHE.mkdir(exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE.resolve()) as folder:
        work = Path(folder)
        files = []
        for i, (src, duration, x, caps) in enumerate(pieces(plan, start, end or total)):
            ass = subtitles(caps, plan["style"]) if caps else ""
            digest = key(
                [
                    1,
                    state["stamp"],
                    state["source"],
                    src,
                    duration,
                    x,
                    ass,
                    plan["gain"],
                ]
            )
            clip = work / f"{i}.mkv" if final else CACHE.resolve() / f"{digest}.mkv"
            files.append(clip)
            if clip.exists():
                continue
            vf = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                f"crop={width}:{height}:(iw-ow)*{x}:(ih-oh)/2,setsar=1,fps=30,format=yuv420p"
            )
            if ass:
                (work / "subs.ass").write_text(ass, encoding="utf-8")
                vf += ",ass=subs.ass"
            args = ["-ss", str(src), "-i", state["source"]]
            if not state["audio"]:
                args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            args += [
                "-map",
                "0:v:0",
                "-map",
                "0:a:0" if state["audio"] else "1:a:0",
                "-t",
                str(duration),
                "-vf",
                vf,
                "-af",
                f"volume={plan['gain']}dB,apad",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                "-c:v",
                "libx264",
                "-preset",
                "fast" if final else "ultrafast",
                "-crf",
                "17" if final else "26",
                "-bf",
                "0",
                "part.mkv",
            ]
            ff(args, work)
            (work / "part.mkv").replace(clip)
        # Relative aliases keep arbitrary project paths out of the concat manifest.
        for i, clip in enumerate(files):
            os.link(clip, work / f"clip{i}.mkv")
        (work / "list.txt").write_text(
            "".join(f"file clip{i}.mkv\n" for i in range(len(files)))
        )
        ff(
            [
                "-f",
                "concat",
                "-i",
                "list.txt",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "output.mp4",
            ],
            work,
        )
        (work / "output.mp4").replace(dest)
    print(dest.resolve())


def snapshot(version):
    require(
        re.fullmatch(r"(draft|review)-[0-9a-f]{24}", version), "버전 이름을 확인하세요."
    )
    p = Path("versions") / version
    plan = read(p / "edit.json")
    require(
        version.endswith(key(plan)) and (p / "preview.mp4").is_file(),
        "시안이 변경되었거나 없습니다.",
    )
    return plan


def srt_captions(path, cuts):
    """Map source SRT cues to the edited timeline without modifying the original."""

    def seconds(t):
        h, m, s, ms = map(int, re.split(r"[:,.]", t))
        require(m < 60 and s < 60, "SRT 시간 형식 오류")
        return h * 3600 + m * 60 + s + ms / 1000

    raw = Path(path).read_text(encoding="utf-8-sig").strip()
    cues = []
    stamp = r"(\d{2,}:\d{2}:\d{2}[,.]\d{3})"
    for block in re.split(r"\n[ \t]*\n+", raw):
        lines = block.strip().splitlines()
        if lines and lines[0].strip().isdigit():
            lines.pop(0)
        m = (
            re.fullmatch(stamp + r"\s*-->\s*" + stamp, lines[0].strip())
            if lines
            else None
        )
        require(m and len(lines) > 1, "UTF-8 SRT의 타임코드와 본문을 확인하세요.")
        start, end = map(seconds, m.groups())
        require(end > start, "SRT 종료 시각은 시작 시각보다 늦어야 합니다.")
        cues.append((start, end, "\n".join(lines[1:])))
    caps = []
    offset = 0
    for c in cuts:
        a, b = c["start"], c["end"]
        for start, end, text in cues:
            left, right = max(a, start), min(b, end)
            if right - left >= 0.00999:
                caps.append(
                    dict(
                        start=round(offset + left - a, 6),
                        end=round(offset + right - a, 6),
                        text=text,
                    )
                )
        offset += b - a
    print(json.dumps(caps, ensure_ascii=False, indent=2))


def map_captions(plan, state):
    transcript = read("transcript.json")
    require(transcript["meta"]["stamp"] == state["stamp"], "전사문과 원본이 다릅니다.")
    caps = []
    offset = 0
    for cut in plan["cuts"]:
        a, b = cut["start"], cut["end"]
        for seg in transcript["segments"]:
            words = seg.get("words") or [seg]
            selected = [w for w in words if a <= (w["start"] + w["end"]) / 2 < b]
            for i in range(0, len(selected), 5):
                group = selected[i : i + 5]
                start = offset + max(a, group[0]["start"]) - a
                end = offset + min(b, group[-1]["end"]) - a
                text = "".join(w["text"] for w in group).strip()
                if text and end - start >= 0.01:
                    caps.append(
                        dict(start=round(start, 4), end=round(end, 4), text=text)
                    )
        offset += b - a
    print(json.dumps(caps, ensure_ascii=False, indent=2))


def check_path(version):
    return Path("versions") / version / "inspection" / "report.json"


def inspect_version(state, version, plan, previous=None, attempts=0, prior=None):
    path = check_path(version)
    preview = path.parent.parent / "preview.mp4"
    info = inspection.prepare(FF, preview, plan, state, version.split("-")[0], previous)
    info.update(version=version, previous=prior, fixes=attempts, assessment=None)
    write(path, info)
    return info


def checked(version):
    path = check_path(version)
    require(path.is_file(), "inspect로 시안을 먼저 검토하세요.")
    info = read(path)
    require(
        info["version"] == version
        and info["preview_sha256"]
        == inspection.digest(path.parent.parent / "preview.mp4"),
        "검토 후 영상이 변경되었습니다. 시안을 다시 생성하세요.",
    )
    return info


def self_review(cmd, args, s, plan):
    v = s["latest"]
    require(v and snapshot(v) == plan, "현재 편집안과 일치하는 시안을 먼저 만드세요.")
    path = check_path(v)
    if cmd == "inspect":
        if not path.exists():
            inspect_version(s, v, plan)
        info = checked(v)
        if args.at is not None:
            return inspection.detail(FF, path.parent.parent / "preview.mp4", args.at)
        print(
            json.dumps(
                dict(info, folder=str(path.parent.resolve())),
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    require(args.version == v, "검토할 시안 버전이 바뀌었습니다.")
    info = checked(v)
    require(not info["assessment"], "이미 검토를 기록했습니다.")
    require(
        args.note.strip() and len(args.note) <= 1200, "간단한 검토 내용을 기록하세요."
    )
    if args.result == "fix":
        require(
            info["fixes"] < inspection.MAX_FIXES,
            "자동 수정은 두 번까지입니다. 남은 문제는 attention으로 편집자에게 알리세요.",
        )
    if args.mode == "manual":
        require(
            args.result == "attention", "직접 보지 못했다면 편집자 확인이 필요합니다."
        )
    info["assessment"] = {
        "mode": args.mode,
        "result": args.result,
        "note": args.note.strip(),
    }
    write(path, info)
    print(args.result)


def make_preview(cmd, plan, s, cut, auto_fix):
    if cmd == "review":
        require(s["cut"] == cut, "먼저 현재 가편을 승인하세요.")
    version = cmd + "-" + key(plan)
    folder = Path("versions") / version
    preview = folder / "preview.mp4"
    prior = s["latest"]
    previous = None
    attempts = 0
    same = prior and prior.startswith(cmd + "-")
    if same and check_path(prior).is_file():
        last = checked(prior)
        decision = last["assessment"] or {}
        if prior == version:
            require(not auto_fix, "변경된 편집안이 없습니다.")
            print(preview.resolve())
            print(version)
            return
        if decision.get("mode") in ("frames", "av"):
            previous = snapshot(prior)
        if decision.get("result") == "fix":
            require(auto_fix, "자동 수정 시 --fix를 사용하세요.")
        if auto_fix:
            require(decision.get("result") == "fix", "수정 사유를 assess로 기록하세요.")
            attempts = last["fixes"] + 1
            require(attempts <= inspection.MAX_FIXES, "자동 수정 횟수를 초과했습니다.")
    else:
        require(not auto_fix, "이전 시안 검토가 필요합니다.")
    if not preview.exists():
        write(folder / "edit.json", plan)
        render(s, plan, preview)
    else:
        require(snapshot(version) == plan, "저장된 시안이 변경되었습니다.")
        print(preview.resolve())
    inspect_version(s, version, plan, previous, attempts, prior if previous else None)
    s.update(latest=version, final=None)
    if cmd == "draft":
        s["cut"] = None
    print(version)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("source")
    for name in ("draft", "review"):
        sub.add_parser(name).add_argument("--fix", action="store_true")
    sub.add_parser("inspect").add_argument("--at", type=float)
    assess = sub.add_parser("assess")
    assess.add_argument("version")
    assess.add_argument("--mode", choices=["frames", "av", "manual"], required=True)
    assess.add_argument(
        "--result", choices=["ready", "fix", "attention"], required=True
    )
    assess.add_argument("--note", required=True)
    for name in ["export", "status", "captions"]:
        sub.add_parser(name)
    for name in ["approve", "restore"]:
        sub.add_parser(name).add_argument("version")
    sub.add_parser("srt").add_argument("path")
    frame = sub.add_parser("frame")
    frame.add_argument("at", type=float)
    handoff = sub.add_parser("premiere")
    handoff.add_argument("--copy-media", action="store_true")
    handoff.add_argument("--rough", action="store_true")
    handoff.add_argument("--language", choices=["auto", "ko", "en"], default="auto")
    sample = sub.add_parser("sample")
    sample.add_argument("start", type=float)
    sample.add_argument("--length", type=float, default=5)
    args = parser.parse_args()
    cmd = args.cmd
    if cmd == "init":
        return init(args.source)
    s = read(STATE)
    if cmd == "status":
        if s["latest"] and check_path(s["latest"]).exists():
            info = read(check_path(s["latest"]))
            s["inspection"] = {k: info[k] for k in ("assessment", "fixes", "warnings")}
        print(json.dumps(s, ensure_ascii=False, indent=2))
        for p in sorted(
            Path("versions").glob("*/preview.mp4"), key=lambda f: f.stat().st_mtime
        ):
            print(p.parent.name)
        return
    require(
        identity(s["source"]) == s["stamp"],
        "원본이 변경됐습니다. 새 프로젝트를 만드세요.",
    )
    if cmd == "restore":
        old = snapshot(args.version)
        write(PLAN, old)
        s.update(latest=None, final=None)
        if s["cut"] != key(old["cuts"]):
            s["cut"] = None
        write(STATE, s)
        return
    plan = read(PLAN)
    if cmd in ("captions", "srt"):
        # Existing cues may still refer to a longer, previous cut.
        plan["captions"] = []
    total = validate(plan, s)
    if cmd in ("inspect", "assess"):
        return self_review(cmd, args, s, plan)
    if cmd == "srt":
        return srt_captions(args.path, plan["cuts"])
    cut = key(plan["cuts"])
    if cmd == "captions":
        return map_captions(plan, s)
    if cmd == "frame":
        number(args.at, 0, s["duration"] - 0.04)
        CACHE.mkdir(exist_ok=True)
        dest = CACHE / f"source-{args.at}.jpg"
        if not dest.exists():
            ff(
                [
                    "-ss",
                    str(args.at),
                    "-i",
                    s["source"],
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=640:-2",
                    str(dest),
                ]
            )
        require(dest.exists(), "프레임을 읽을 수 없습니다.")
        print(dest.resolve())
        return
    if cmd == "sample":
        number(args.length, 0.1, 30)
        number(args.start, 0, total - 0.05)
        dest = Path("samples") / (key([plan, args.start, args.length]) + ".mp4")
        length = min(total - args.start, args.length)
        render(s, plan, dest, args.start, args.start + length)
        inspection.sheets(
            dest, dest.with_suffix(""), [t * length / 6 for t in range(6)]
        )
        return
    if cmd in ("draft", "review"):
        make_preview(cmd, plan, s, cut, args.fix)
    elif cmd == "approve":
        v = args.version
        require(
            v == s["latest"] and snapshot(v) == plan,
            "최신 시안과 편집안이 일치하지 않습니다.",
        )
        verdict = checked(v)["assessment"]
        require(
            verdict and verdict["result"] in ("ready", "attention"),
            "먼저 시안을 직접 검토하고 assess로 결과를 기록하세요.",
        )
        if v.startswith("draft-"):
            s.update(cut=cut, final=None)
        else:
            require(s["cut"] == cut, "가편 승인이 필요합니다.")
            s["final"] = v
    elif cmd == "premiere":
        v = s["latest"]
        approved = (v and v.startswith("draft-")) if args.rough else s["final"] == v
        require(
            v and approved and s["cut"] == cut and snapshot(v) == plan,
            "현재 가편 승인이 필요합니다."
            if args.rough
            else "현재 시사본을 먼저 승인하세요.",
        )
        if check_path(v).exists():
            checked(v)
        from premiere import package

        print(package(s, plan, v, args.copy_media, args.language))
        return
    elif cmd == "export":
        v = s["final"]
        require(
            v and v == s["latest"] and snapshot(v) == plan and s["cut"] == cut,
            "현재 시사본을 먼저 승인하세요.",
        )
        if check_path(v).exists():
            checked(v)
        dest = Path("exports") / (v + ".mp4")
        if dest.exists():
            print(dest.resolve())
        else:
            render(s, plan, dest, final=True)
        return
    write(STATE, s)


if __name__ == "__main__":
    reports.notify(reports.flush)
    try:
        main()
    except Exception as exc:
        reports.failure(sys.argv[1] if len(sys.argv) > 1 else "", exc)
        raise SystemExit(f"편집 중단 · {exc}") from exc
