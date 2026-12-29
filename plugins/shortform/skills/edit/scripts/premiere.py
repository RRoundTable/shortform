"""Premiere handoff from approved cuts. No video encoding or Adobe installation needed."""

import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import av


def media_info(source, duration):
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        frame = next(container.decode(stream), None)
        if frame is None:
            raise ValueError("원본의 첫 프레임을 읽을 수 없습니다.")
        fps = stream.average_rate or stream.guessed_rate
        if not fps:
            raise ValueError("원본 fps를 확인할 수 없습니다.")
        rates = [Fraction(n) for n in range(10, 241)] + [
            Fraction(n * 1000, 1001) for n in (24, 30, 48, 60, 120)
        ]
        rate = min(rates, key=lambda r: abs(r - fps))
        if abs(rate - fps) > 0.005:
            raise ValueError(
                "일정한 프레임 속도의 원본으로 변환하고 편집안을 다시 확인하세요."
            )
        length = (
            float(stream.duration * stream.time_base) if stream.duration else duration
        )
        if stream.frames and abs(stream.frames - length * rate) > 1.1:
            raise ValueError(
                "가변 프레임 영상입니다. 고정 fps로 변환한 원본이 필요합니다."
            )
        w, h = stream.width, stream.height
        if frame.rotation % 180:
            w, h = h, w
        audio = container.streams.audio[0] if container.streams.audio else None
        channels = audio.channels if audio else 0
        if channels > 2:
            raise ValueError("모노 또는 스테레오 원본을 사용하세요.")
        tc = stream.metadata.get(
            "timecode", container.metadata.get("timecode", "00:00:00:00")
        )
        return dict(
            rate=rate,
            width=w,
            height=h,
            channels=channels,
            sample=audio.sample_rate if audio else 0,
            frames=stream.frames or round(length * rate),
            tc=tc,
        )


def node(parent, tag, value=None, **attrs):
    child = ET.SubElement(parent, tag, attrs)
    if value is not None:
        child.text = str(value)
    return child


def fields(parent, **items):
    for tag, value in items.items():
        node(parent, tag, value)


def rate(parent, fps):
    fields(
        node(parent, "rate"),
        timebase=round(fps),
        ntsc="FALSE" if fps.denominator == 1 else "TRUE",
    )


def timecode(parent, fps, tc="00:00:00:00"):
    m = re.fullmatch(r"(\d\d):(\d\d):(\d\d)([:;])(\d{2,3})", tc)
    if not m:
        raise ValueError("원본 타임코드 형식을 확인하세요.")
    h, minute, sec, frame = map(int, [m[1], m[2], m[3], m[5]])
    minutes = h * 60 + minute
    count = (minutes * 60 + sec) * round(fps) + frame
    drop = m[4] == ";" and fps.denominator == 1001 and round(fps) % 30 == 0
    if drop:
        count -= 2 * (round(fps) // 30) * (minutes - minutes // 10)
    item = node(parent, "timecode")
    rate(item, fps)
    fields(item, string=tc, frame=count, displayformat="DF" if drop else "NDF")


def video_spec(parent, fps, w, h):
    spec = node(parent, "samplecharacteristics")
    rate(spec, fps)
    fields(
        spec,
        width=w,
        height=h,
        anamorphic="FALSE",
        pixelaspectratio="square",
        fielddominance="none",
    )


def source_file(clip, path, meta, full):
    f = node(clip, "file", id="file-1")
    if not full:
        return
    url = path.as_uri().replace("file:///", "file://localhost/", 1)
    fields(f, name=path.name, pathurl=url)
    rate(f, meta["rate"])
    node(f, "duration", meta["frames"])
    timecode(f, meta["rate"], meta["tc"])
    media = node(f, "media")
    video_spec(node(media, "video"), meta["rate"], meta["width"], meta["height"])
    if meta["channels"]:
        audio = node(media, "audio")
        fields(
            node(audio, "samplecharacteristics"), depth=16, samplerate=meta["sample"]
        )
        node(audio, "channelcount", meta["channels"])


def motion(clip, meta, x):
    scale = max(1080 / meta["width"], 1920 / meta["height"])
    offset = (0.5 - x) * (meta["width"] * scale - 1080)
    effect = node(node(clip, "filter"), "effect")
    fields(
        effect,
        name="Basic Motion",
        effectid="basic",
        effectcategory="motion",
        effecttype="motion",
        mediatype="video",
    )
    fields(
        node(effect, "parameter"),
        parameterid="scale",
        name="Scale",
        value=round(100 * scale, 6),
    )
    center = node(effect, "parameter")
    fields(center, parameterid="center", name="Center")
    fields(node(center, "value"), horiz=round(offset / 1080, 8), vert=0)
    return f"Scale {scale * 100:.2f}% · Position ({540 + offset:.1f}, 960)"


def timeline(path, meta, cuts):
    fps = meta["rate"]
    root = ET.Element("xmeml", version="5")
    seq = node(root, "sequence", id="sequence-1")
    node(seq, "name", "Shortform 9x16")
    duration = node(seq, "duration")
    rate(seq, fps)
    timecode(seq, fps)
    media = node(seq, "media")
    video = node(media, "video")
    video_spec(node(video, "format"), fps, 1080, 1920)
    tracks = [node(video, "track")]
    if meta["channels"]:
        audio = node(media, "audio")
        node(audio, "numOutputChannels", 2)
        fields(
            node(node(audio, "format"), "samplecharacteristics"),
            depth=16,
            samplerate=48000,
        )
        tracks.extend(node(audio, "track") for _ in range(meta["channels"]))
    cursor = 0
    elapsed = Fraction(0)
    notes = []
    for i, cut in enumerate(cuts, 1):
        # Round cumulative edit points, not individual durations, to avoid drift.
        elapsed += Fraction(str(cut["end"])) - Fraction(str(cut["start"]))
        end = round(elapsed * fps)
        length = end - cursor
        first = round(Fraction(str(cut["start"])) * fps)
        if length < 1 or first + length > meta["frames"] + 1:
            raise ValueError(f"{i}번 컷이 원본 프레임 범위를 벗어납니다.")
        first = min(first, meta["frames"] - length)
        if first < 0:
            raise ValueError("컷이 원본보다 깁니다.")
        refs = [f"clipitem-{(i - 1) * len(tracks) + k + 1}" for k in range(len(tracks))]
        for k, track in enumerate(tracks):
            clip = node(track, "clipitem", id=refs[k])
            fields(clip, name=path.name, enabled="TRUE", duration=meta["frames"])
            rate(clip, fps)
            fields(clip, start=cursor, end=end)
            node(clip, "in", first)
            node(clip, "out", first + length)
            source_file(clip, path, meta, i == 1 and k == 0)
            if k:
                fields(node(clip, "sourcetrack"), mediatype="audio", trackindex=k)
            else:
                transform = motion(clip, meta, cut["x"])
                notes.append(
                    f"{i:02}  {first}–{first + length} → {cursor}–{end}  {transform}"
                )
            if len(tracks) > 1:
                for j, ref in enumerate(refs):
                    link = node(clip, "link")
                    fields(
                        link,
                        linkclipref=ref,
                        mediatype="audio" if j else "video",
                        trackindex=j or 1,
                        clipindex=i,
                    )
                    if j and len(tracks) == 3:
                        node(link, "groupindex", 1)
        cursor = end
    duration.text = str(cursor)
    ET.indent(root)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'
        + ET.tostring(root, encoding="unicode"),
        notes,
        cursor,
    )


def stamp(ms):
    minutes, rem = divmod(ms, 60000)
    h, m = divmod(minutes, 60)
    return f"{h:02}:{m:02}:{rem // 1000:02},{rem % 1000:03}"


def captions(folder, cues, limit, language):
    if not cues:
        return None
    dual = any("en" in cap for cap in cues)
    if language == "auto":
        language = (
            "ko" if dual or any(re.search("[가-힣]", c["text"]) for c in cues) else "en"
        )
    if language == "en" and dual:
        raise ValueError("한영 병기 시 첫 줄은 한국어로 설정하세요.")
    files = {}
    for c in sorted(cues, key=lambda c: c["start"]):
        a = min(round(c["start"] * 1000), limit - 1)
        b = min(limit, max(a + 1, round(c["end"] * 1000)))
        lines = {language: c["text"]}
        if dual:
            if "en" in c:
                lines["en"] = c["en"]
            lines["ko-en"] = "\n".join(lines.values())
        for lang, text in lines.items():
            entries = files.setdefault(lang, [])
            text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
            entries.append(f"{len(entries) + 1}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n")
    folder.mkdir()
    for lang, entries in files.items():
        (folder / f"{lang}.srt").write_text("".join(entries), encoding="utf-8-sig")
    return "ko-en.srt" if dual else language + ".srt"


def package(state, plan, version, copy_media, language):
    original = Path(state["source"]).resolve(strict=True)
    meta = media_info(original, state["duration"])
    base = Path("exports").resolve()
    base.mkdir(exist_ok=True)
    name = f"Premiere-{version}-{'media' if copy_media else 'linked'}-{language}"
    dest = base / name
    # Never replace files the editor may have modified in a previous delivery.
    n = 1
    while dest.exists():
        n += 1
        dest = base / f"{name}-{n}"
    with tempfile.TemporaryDirectory(dir=base) as scratch:
        folder = Path(scratch) / "package"
        folder.mkdir()
        target = original
        if copy_media:
            (folder / "Media").mkdir()
            shutil.copy2(original, folder / "Media" / original.name)
            target = dest / "Media" / original.name
        xml, notes, frames = timeline(target, meta, plan["cuts"])
        (folder / "timeline.xml").write_text(xml, encoding="utf-8")
        shutil.copyfile(
            Path("versions") / version / "preview.mp4", folder / "preview.mp4"
        )
        sub = captions(
            folder / "Captions",
            plan["captions"],
            round(frames * 1000 / meta["rate"]),
            language,
        )
        caption_step = (
            f"Captions/{sub} 파일을 가져와 시퀀스 시작점에 놓으세요. 다른 언어 파일은 대체용입니다."
            if sub
            else "이 시안에는 자막이 없습니다."
        )
        media_step = (
            "Media 폴더의 원본을 연결하세요."
            if copy_media
            else "원본을 복사하지 않았습니다. 오프라인이면 원래 파일을 다시 연결하세요."
        )
        style = plan["style"]
        guide = f"""Premiere Pro에서 이어서 편집하기

1. 새 프로젝트에서 파일 > 가져오기로 timeline.xml을 엽니다. {media_step}
2. Shortform 9x16 시퀀스를 엽니다. {caption_step}
3. preview.mp4와 첫 컷, 마지막 컷, 구도, 자막 싱크를 비교하고 새 프로젝트로 저장하세요.

1080×1920 · {float(meta["rate"]):.3f} fps · {len(notes)}컷 · {frames}프레임
컷 경계는 원본 프레임에 맞췄습니다. 30fps 시안과 컷 위치나 길이가 조금 다를 수 있습니다.
자막 서식과 원음 게인은 Premiere에서 직접 맞추세요. 구도도 가져오기 후 확인하세요.
글꼴 {style["font"]} · 크기 {style["size"]}px · 색상 #{style["color"]} · 외곽선 {style["outline"]}px · 기본 중심 높이 {style["y"] * 100:.1f}% · 원음 {plan["gain"]:+g} dB

Skydive에 요청할 때
“이 폴더의 timeline.xml을 Premiere 새 프로젝트에 가져와 주세요. 미디어가 오프라인이면 멈춰 주세요. Shortform 9x16 시퀀스를 복제한 뒤 복제본을 열어 주세요. {caption_step} 컷이 {len(notes)}개인지 확인하고 저장 전에 보여 주세요. 기존 프로젝트를 덮어쓰지 마세요.”

컷별 원본 프레임 → 시퀀스 프레임 (끝 프레임 제외) · 모션 기준값
"""
        (folder / "START-HERE.txt").write_text(
            guide + "\n".join(notes) + "\n", encoding="utf-8"
        )
        folder.rename(dest)
    return dest
