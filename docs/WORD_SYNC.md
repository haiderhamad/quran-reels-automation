# Catalog word sync

The [Read 92 timing inventory](WORD_DATA.md) and translation fingerprints are bundled with the worker. They cover all 2,209 shortlist keys. This candidate is off by default. It requires the complete, matching Read 92 recording and the configured original editions. A different reciter, changed source or wrong recording fails verification. Keep the existing source and publication permissions in place.

## Hosted checks and rollout

The existing repository safety workflow discovers the tracked tests on a standard Ubuntu runner. No alignment model, Mac, OCR, API token or extra scheduled job is required for these tests. The offline checks verify the complete inventory, exercise real libass measurement on 2:52, reject substituted recordings. They do not download all recordings or send media.

```sh
python3 -m unittest tests.test_catalog_sync tests.test_word_sync
```

This isolated test branch includes only the timing compiler, renderer, evidence checks and review tools. The production workflow is unchanged.

The pilot maps independent English and German meaning spans for Al-Baqarah 35, 125, 177, 182 and 192. Elsewhere, Arabic advances in groups of up to four spoken words with at most two lines. Each translation stays whole until the verse changes. No word-count interpolation is used. Oversize layouts fail closed. The worker reuses bundled acoustic rechecks including 18 additional matching Al-Baqarah records. In the current inventory, 1,594 keys pass clock validation, 323 lack an accepted recheck and 292 stop at an interval violation. Only 2:177 uses phrase mappings in catalog mode. The four other phrase maps remain preview-only. A historical 1:1 window of 300–3,240 ms cannot use the 0–3,200 ms catalog record. Changed windows require distinct verification. These are first failure counts, not a count of publishable reels.

## Make a private MP4

Use the repository Python environment (3.12), bundled fonts and FFmpeg with libass, H.264 and AAC. Put the complete Read-92 surah MP3 and an operator-owned JSON file outside the repository. The JSON object contains these fields.

| Field | Required input |
| --- | --- |
| `surah` | Integer surah number for catalog mode. Omit only for the original five-verse pilot. |
| `ayah` | Integer ayah number in that surah |
| `arabic_text` | Exact canonical Uthmani text, including pause signs |
| `translations` | An array of two objects in English, German order. Each has `language`, `text`, `footnotes`, `translation_key` and `translation_version`. Use the original strings, including an empty string for absent notes. |

Use `en` / `english_rwwad` / `1.0.19` and `de` / `german_rwwad` / `1.0.15`. An updated translation needs new review. The preview checks the text and notes against the pinned digests. It uses no publishing credentials, network or dashboard settings.

```sh
python3 -m scripts.preview_word_sync /private/input.json /private/002.mp3 /private/review.mp4
python3 -m unittest tests.test_word_sync
```

The output path must be new. The plain background isolates reading and word movement. The tool uses a 160 px Arabic starting size, a 50 px translation size and at most two Arabic lines. A short QA example such as 2:192 does not establish publication eligibility. The 70.240 s 2:187 is excluded.

## Timing contract

- [Voltarostudio word timings](https://huggingface.co/datasets/voltarostudio/quran-word-timings-mp3quran) for `timings/yasser-dosari/002.json`, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Source SHA-256 `cb4f75def0de0e343ac8494e94d6cd9e043ead3ca0205a207330321517f8206d`. The [review bundle](../engine/word_samples.json) extracts five ayahs, adds source identities, acoustic rechecks and proposed semantic spans. The recording digest and bundle digest are pinned in [word_sync.py](../engine/word_sync.py).
- Event rows carry a one-based word position, absolute start and end milliseconds, and confidence. Preserve heard order, including repeated positions. Arabic page starts refer to spoken words. English and German pairs give the first Arabic position and cumulative translation word count. Each language must reconstruct exactly. The Arabic text stays intact around pause marks.
- The display waits for the first spoken word regardless of the normal subtitle lead. A pause clears the active colour. A repeat reuses the same source position. The libass encoding is -1 during measurement and display to keep inline colour runs in RTL order. Compare painted frames against the same encoding without colour.
- The pilot uses 0.5 for triage and 160 ms for recheck agreement. These are experimental. A weak score needs a second acoustic check. Disagreement mutes a whole Arabic panel. Uncertain start boundaries, incomplete evidence or changed text block the preview. Never extend the audio to match the final visual event. For 2:177 and 2:35 the final event extends 340 ms beyond the selected audio, so the display ends at the recording window. Review the ending by ear.
- Recheck only during preparation in an isolated QA environment. Use [quran-word-align 0.4.0](https://github.com/voltarostudio/quran-word-align) and the [pinned ONNX model](https://huggingface.co/Abdou/quran-asr-tiny) at `~/.cache/quran-word-align/quran-asr-tiny.int8.onnx`. Run `python3 -m scripts.recheck_word_timings /private/002.mp3 /private/recheck.json` with that CLI on PATH. Add `--surah 2` to recheck the full shortlist for that recording, or supply another surah number and its matching MP3. It widens each low-score window by three seconds at both ends. The script checks the recording and model hashes and writes a new review file. It cannot update the bundle or approve publication.
- New recordings, editions, segmentation, tools or timing data require regeneration and independent review. Carry the timing credit and change notice into any authorized distribution. Audio, translations and Quran text have separate permissions.
