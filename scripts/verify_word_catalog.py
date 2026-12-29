"""Reconstruct the candidate timing bundle offline and compare its exact bytes."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import unicodedata

from engine.audio import parse_surah_timing_payload
from engine.calm_reels_scope import CATALOG_FILE, CATALOG_SHA256
from engine.word_sync import spoken_units

BUNDLE = CATALOG_FILE.parents[2] / "engine/word_catalog.json"


def checked(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Unexpected digest for {path.name}")
    return raw


def letters(word):
    # Compare positional correspondence across two orthographies only.
    # The unmodified Uthmani display text must separately match the frozen SHA.
    decomposed = unicodedata.normalize("NFD", word.replace("ى", "ي"))
    return "".join(c for c in decomposed if ("ء" <= c <= "ي" and c != "ـ") or c == "ٱ")


def reconstruct(root):
    entries = json.loads(checked(CATALOG_FILE, CATALOG_SHA256))["ayahs"]
    text = {v["verse_key"]: v["text_uthmani"].strip()
            for v in json.loads((root / "uthmani-all.json").read_bytes())["verses"]}
    hafs = json.loads(checked(root / "hafs-words.json",
                              "f5e3d64b1e3979989b2851a3e3eab5cd50fdcc30e1b1c131f77dfefc29f9be69"))
    manifest = checked(root / "audio-sha256.csv",
                       "1f6f4c08e8c5d33ddeca29f352041f7fae8129fea8a6bf5747a2b132b91e1e6e")
    audio = {int(r["surah"]): r["sha256"] for r in csv.DictReader(manifest.decode().splitlines())
             if r["reciter"] == "yasser-dosari" and r["read_id"] == "92"}
    files = hashlib.sha256()
    timings, events = {}, {}
    for surah in sorted({int(row["key"].split(":")[0]) for row in entries}):
        raw = (root / f"{surah:03}.json").read_bytes()
        files.update(raw)
        events[surah] = json.loads(raw)
        timings[surah] = parse_surah_timing_payload(
            (root / "read92" / f"{surah}.json").read_bytes(), expected_surah=surah)
    if files.hexdigest() != "1ddef311dd674a74bfc81c724f7a5043cf7bfb6cc3e52333a4159e79f206a5cb":
        raise ValueError("Unexpected word timing source files")

    result = {}
    for row in entries:
        key = row["key"]
        surah, ayah = map(int, key.split(":"))
        timing = timings[surah].get_ayah_timing(ayah)
        digest = hashlib.sha256(text[key].encode()).hexdigest()
        if digest != row["arabic_sha256"]:
            raise ValueError(f"Arabic digest mismatch at {key}")
        words = spoken_units(text[key])
        if [[i, letters(w)] for i, w in enumerate(words, 1)] != [[i, letters(w)] for i, w in hafs[key]]:
            raise ValueError(f"Word correspondence mismatch at {key}")
        rows = events[surah][str(ayah)]
        previous = furthest = 0
        for position, left, right, score in rows:
            if not (1 <= position <= min(furthest + 1, len(words))
                    and previous <= left < right and 0 <= score <= 1):
                raise ValueError(f"Invalid event at {key}")
            previous = right
            furthest = max(position, furthest)
        if not rows or rows[-1][0] != len(words):
            raise ValueError(f"Incomplete word coverage at {key}")
        source = dict(verse=key, start=timing.start_ms, end=timing.end_ms, ar=digest)
        result[key] = dict(events=rows, source=source, audio_sha256=audio[surah])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    args = parser.parse_args()
    records = reconstruct(args.sources)
    expected = (json.dumps(records, separators=(",", ":")) + "\n").encode()
    if BUNDLE.read_bytes() != expected:
        raise SystemExit("Catalog differs from source reconstruction")
    weak = {k for k, r in records.items() if any(e[3] < 0.5 for e in r["events"])}
    outside = {k for k, r in records.items() if any(
        not (r["source"]["start"] <= left < r["source"]["end"]
             and left + 10 <= right <= r["source"]["end"] + 500)
        for _, left, right, _ in r["events"])}
    print(f"{len(records)} verified candidates, {len(weak)} weak, {len(outside)} outside window,"
          f" {len(records) - len(weak | outside)} clear both initial filters")
    print(hashlib.sha256(expected).hexdigest())


if __name__ == "__main__":
    main()
