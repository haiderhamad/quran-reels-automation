"""Private, network-free QA with an operator-provided recording and exact text."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from engine.quran import STANDARD_SURAH_METADATA
from engine.renderer import (
    RenderAyah, RenderBackground, RenderConfig, RenderRequest, RenderTranslation,
    render_reel, resolve_ffmpeg_binary,
)
from engine.subtitles import SubtitleConfig
from engine import catalog_sync, word_sync


def review_ayah(number, arabic, translations, *, surah=None):
    data = word_sync.sample(number) if surah is None else catalog_sync.record(f"{surah}:{number}")
    source = data["source"]
    if tuple(item.language for item in translations) != ("en", "de"):
        raise word_sync.SyncError("Supply the pinned English and German translations in order")
    ayah = RenderAyah(2 if surah is None else surah, number, arabic, translations[0].text, translations[0].footnotes,
                      source["start"], source["end"], translations=translations)
    if surah is None:
        word_sync.timeline(ayah, data)
    else:
        catalog_sync.cues(ayah)
    return ayah


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local JSON as documented in docs/WORD_SYNC.md")
    parser.add_argument("recording", type=Path, help="Complete Read-92 surah MP3")
    parser.add_argument("output", type=Path, help="New private .mp4 path")
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix.lower() != ".mp4":
        parser.error("Choose a new MP4 file")
    raw = json.loads(args.source.read_text(encoding="utf-8"))
    surah = raw.get("surah")
    ayah = review_ayah(raw["ayah"], raw["arabic_text"],
                       tuple(RenderTranslation(**row) for row in raw["translations"]), surah=surah)
    if surah is None:
        word_sync.verify_audio(args.recording)
    else:
        catalog_sync.verify_recording(RenderRequest(surah, *STANDARD_SURAH_METADATA[surah][:2],
                                                   (ayah,), str(args.recording), (), str(args.output)))
    config = RenderConfig(
        fonts_dir=str(Path(__file__).resolve().parents[1] / "assets/fonts"),
        word_sync_catalog=surah is not None, word_sync_preview=surah is None,
        allow_unverified_alignment_preview=surah is None,
        subtitle_config=SubtitleConfig(arabic_font_size=160, translation_font_size=50,
                                       header_style="plain_text", header_backing_intensity="none"),
    )
    with TemporaryDirectory() as work:
        bg = Path(work) / "plain.mp4"
        duration = int(ayah.duration_seconds) + 1
        subprocess.run([resolve_ffmpeg_binary(), "-v", "error", "-f", "lavfi", "-i",
                        f"color=c=0x20332e:s=360x640:r=30:d={duration}", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(bg)], check=True)
        request = RenderRequest(ayah.surah_number, *STANDARD_SURAH_METADATA[ayah.surah_number][:2], (ayah,), str(args.recording),
                                (RenderBackground(str(bg), duration, 0),), str(args.output), seed=177)
        render_reel(request, config)
    print(f"PRIVATE REVIEW ONLY | {ayah.surah_number}:{ayah.ayah_number} | {ayah.duration_seconds:.3f}s | "
          "Timings adapted from Voltarostudio, CC BY 4.0")


if __name__ == "__main__":
    main()
