# Read 92 word timing data

[The candidate catalog](../engine/word_catalog.json) covers the 2,209 keys in the [frozen editorial shortlist](../data/editorial/calm_reels_shortlist_v1.json), across 110 surahs. No other verses are included. The file contains 29,125 heard events, including repetitions. This is a source inventory for review. It grants no publishing approval.

## Credit and modifications

[Quran word timings on mp3quran.net recordings, v3.9, by Voltaro Studio](https://huggingface.co/datasets/voltarostudio/quran-word-timings-mp3quran/tree/ddebcba3e10c18bec78c85fef86740f00d062f4b), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Retain this attribution and change notice with distributions. The original source credits MP3Quran for recordings and the King Fahd Complex for its reference words. Audio, text and translation rights are separate.

We selected Yasser Al-Dosari, Hafs, read 92. We indexed the original event arrays by verse and attached each recording's SHA-256 from the upstream manifest, the frozen display text's SHA-256 and MP3Quran ayah boundaries. The event columns are one-based position, absolute start and end milliseconds in the full surah, and model confidence. No timings were shifted or interpolated. The manifest identifies the expected recordings. Each actual MP3 still requires a byte check.

## Offline verification

Prepare one external directory with the following inputs.

- From the linked revision, copy `audio-sha256.csv`, `hafs-words.json` and the files inside `timings/yasser-dosari/` directly into that directory, e.g. `002.json`.
- Save the original [MP3Quran verse timing responses](https://mp3quran.net/api/v3/ayat_timing?surah=2&read=92) for each required surah in `read92/<number>.json` without zero padding. Keep read 92 fixed.
- Supply `uthmani-all.json` with a `verses` array of `verse_key` and `text_uthmani` fields matching the frozen hashes.

From the repository root run `python3.12 -m scripts.verify_word_catalog /path/to/inputs`. This offline check pins the manifest, Hafs reference and ordered source files. It compares base letters by position across orthographies, checks the exact display text digest separately, validates heard order and coverage, then reconstructs the bundle byte for byte. It does not listen to recordings or assess translation layout.

All 2,209 records passed the structural checks. Before any pilot rechecks, 387 contain confidence below 0.5 and 309 fail the interval rules (start inside the ayah, duration at least 10 ms, end at most 500 ms beyond the ayah). The groups overlap by 61. This leaves 1,574 passing both initial filters. Retaining flagged source rows allows independent review without changing the recording or treating those rows as approved.

## Acoustic rechecks

The separate `word_rechecks.json` contains 18 accepted candidate arrays from a second local alignment of Read 92 surah 002 using [the pinned review tool](WORD_SYNC.md). The input bundle remains unchanged. Of 29 weak verses, two already had pilot checks. Seven additional candidates had doubtful boundaries, one exceeded its interval and one changed word order. None of those nine were promoted. The timing identity is SHA-256 over the concatenated lowercase hex digests of the original timing bundle and recheck file. No recording bytes are included.
