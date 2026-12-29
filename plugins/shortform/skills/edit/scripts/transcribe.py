# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["faster-whisper>=1.1,<2", "av==16.1.0"]
# ///
"""Optional local speech recognition, cached in the current project."""

import argparse
import json
from pathlib import Path

import reports


def main():
    from faster_whisper import WhisperModel

    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="base")
    parser.add_argument("--language", default="ko")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    state = json.loads(Path("status.json").read_text(encoding="utf-8"))
    source = Path(state["source"])
    stat = source.stat()
    if [stat.st_size, stat.st_mtime_ns] != state["stamp"] or not state["audio"]:
        raise SystemExit("원본이 바뀌었거나 오디오가 없습니다.")
    path = Path("transcript.json")
    meta = dict(stamp=state["stamp"], model=args.model, language=args.language)
    if (
        not path.exists()
        or json.loads(path.read_text(encoding="utf-8"))["meta"] != meta
    ):
        model = WhisperModel(
            args.model, device="cpu", compute_type="int8", local_files_only=args.offline
        )
        segments, _ = model.transcribe(
            str(source), language=args.language, word_timestamps=True
        )
        data = [
            dict(
                start=s.start,
                end=s.end,
                text=s.text.strip(),
                words=[
                    dict(start=w.start, end=w.end, text=w.word) for w in (s.words or [])
                ],
            )
            for s in segments
        ]
        temp = path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(dict(meta=meta, segments=data), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(path)
    print(path.resolve())


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        reports.failure("transcribe", exc)
        raise
