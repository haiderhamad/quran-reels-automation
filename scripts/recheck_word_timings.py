"""Recompute weak Read-92 events offline with wider CTC context, for review only."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

AUDIO = "d390ae18bf320e6073e4736a72e8dd4a24ea363a80ab4696281e2b990d2aeb25"
MODEL = "58de6db034bb4f6516b3bc1c68e7a0ac4e77abffe603a550ee87b39dcd0c7ac6"


def check(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected digest for {path.name}")


def weak_records(surah):
    from engine import catalog_sync, word_sync
    catalog = catalog_sync._load("word_catalog.json", catalog_sync.SOURCE_HASH)
    rows = {key.split(":")[1]: row for key, row in catalog.items() if key.startswith(f"{surah}:")}
    if not rows or len({row["audio_sha256"] for row in rows.values()}) != 1:
        raise ValueError("Missing or inconsistent catalog surah")
    return {n: row for n, row in rows.items()
            if any(event[3] < word_sync.MIN_CONFIDENCE for event in row["events"])}


def recheck(audio, executable, number, start, end, surah=2):
    """Align the same recording with 3s of neighbouring recitation on each side."""
    with TemporaryDirectory() as work:
        folder = Path(work)
        origin = max(0, start - 3000)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-af",
                        f"atrim=start={origin / 1000}:end={(end + 3000) / 1000},asetpts=PTS-STARTPTS",
                        "-ar", "16000", "-ac", "1", str(folder / "clip.wav")], check=True)
        timing = folder / "window.json"
        timing.write_text(json.dumps([dict(ayah=number, start_ms=start-origin, end_ms=end-origin)]))
        subprocess.run([executable, "file", str(folder / "clip.wav"), str(surah), "--timings", str(timing),
                        "--margin", "3", "--out", work], check=True)
        rows = json.loads((folder / f"{surah:03}.json").read_text())[str(number)]
        return [[pos, left+origin, right+origin, score] for pos, left, right, score in rows]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--aligner", default=shutil.which("quran-word-align"))
    parser.add_argument("--surah", type=int, help="Recheck the weak catalog records for one surah")
    args = parser.parse_args()
    if args.surah is None:
        data = json.loads((Path(__file__).resolve().parents[1] / "engine/word_samples.json").read_text())
        check(args.audio, AUDIO)
    else:
        data = weak_records(args.surah)
        if not data:
            parser.exit(0, "No weak records for this surah.\n")
        check(args.audio, next(iter(data.values()))["audio_sha256"])
    check(Path.home() / ".cache/quran-word-align/quran-asr-tiny.int8.onnx", MODEL)
    checks = {}
    for number, item in data.items():
        if any(event[3] < .5 for event in item["events"]):
            s = item["source"]
            checks[number] = recheck(args.audio, args.aligner, int(number), s["start"], s["end"], args.surah or 2)
    with args.output.open("x") as target:
        json.dump(checks, target, indent=2)
