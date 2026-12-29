# Catalog word sync

The [Read 92 timing inventory](WORD_DATA.md) and translation fingerprints are bundled with the worker. They cover all 2,209 shortlist keys. This candidate is off by default. It requires the complete, matching Read 92 recording and the configured original editions. A different reciter, changed source or wrong recording fails verification. Keep the existing source and publication permissions in place.

## Hosted checks and rollout

The existing Ubuntu safety workflow discovers the tracked tests. The scheduled rehearsal ticks the Berlin scheduler twice, claims one slot, runs the generation worker for 2:43, encodes H.264/AAC with native subtitles and runs the final OpenCV safety check. It uses a generated background, a silent fixture with its own test digest and the dashboard sample text. Storage, provider responses, delivery and receipts are simulated. No live posting account or alignment model is needed. The test blocks Python socket connections and verifies that a pending receipt cannot count as a confirmed post.

With the normal Python dependencies, verified CV models, fonts and FFmpeg installed, run the following from the repository root.

```sh
python3 -m unittest tests.test_catalog_sync tests.test_word_sync tests.test_word_windows tests.test_dry_cycle
```

The isolated test branch leaves the production workflows unchanged.

## Coverage and limitations

All 2,209 shortlist keys passed the timing replay. The final nine use [reviewed pause groups](WORD_DATA.md#pause-groups) to retain every heard restart. Duration eligibility remains separate. The 101.341-second 24:31 requires its own opt-in. The scheduler records a refusal before trying the next eligible candidate. A historical 1:1 window of 300–3,240 ms cannot use the 0–3,200 ms catalog record. A clock pass does not certify layout, recitation rights, publication duration or live delivery.

Arabic pages contain at most four spoken words and two visible lines. The renderer can move a visual break earlier to avoid a doubtful start. Translation changes are independently anchored to Arabic word positions. Both languages have phrase maps on 831 keys. English alone has a map on 7:10, 8:51, 15:20, 15:55, 17:105 and 36:26, where a German split would shorten reading time. The remaining 1,372 keys use whole translations. Of 563 recordings lasting at least 20 seconds, 562 have both maps. Keep 19:93 intact to preserve the negation and exception together. These counts include duration holds. Check uninterrupted display time across every restart, including cases like 2:187 where a repeated word can briefly bring back a long translation. The offline replay checks at least 1.5 seconds per split translation panel outside the separate 2:177 pilot. This is a regression check, not a reading-speed guarantee. Each unmapped language retains the complete verse. A short verse may already express one complete thought. Long unmapped translations may still fail layout. These candidate mappings need editorial review before deployment.

## Long recordings and notes

For 24:31 alone, keep the maximum at 70 seconds, set `QURAN_REELS_WORD_SYNC=true` and `QURAN_REELS_NUR_31=true`, and leave `QURAN_REELS_LONG_OWNER_AYAH=false`. Both duration permissions default to false. Only the single owner selection at Read 92 offsets 523559–624900 ms qualifies for the Nur exception. The recording digest must match. The worker keeps the full 101.341 seconds at normal speed and rechecks permission if it selects an alternate. Three distinct compatible verified clips of 35 seconds each cover the full window with two 0.75-second crossfades using `auto_prefer_single` and three allowed clips.

The separate `QURAN_REELS_LONG_OWNER_AYAH=true` switch with word sync permits only the original nine exact windows up to 90 seconds (2:187, 2:259, 4:23, 5:6, 10:24, 22:5, 24:61, 33:50 and 58:22). It cannot enable 24:31. This rehearsal does not activate the worker or provision its database. Deployment requires a matching dispatch guard, verified background coverage and separate approval.

Notes use numbered references, sentence endings and clauses to select page breaks. For 39 difficult English notes, reviewed token boundaries are keyed by the normalized text digest at the default 100-character capacity. Other text uses the bilingual rules. A long indivisible token remains intact. Sequential note cards are independent of word highlighting.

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

## Scheduled timing refusals

The candidate scheduler requires the owner slot migration and the catalog switch. A verified timing refusal before upload records a hold for the affected keys and tries the next eligible candidate in the same claimed slot. Held keys do not count as published. The worker stops after 32 total attempts, exhaustion or a repeated selection. The matching database migration is required. Six source or context concerns remain on editorial hold. A verified pool too short for a candidate can trigger a hold. An empty pool cannot. Contextual passage proposals require separate owner approval before dispatch. An uncertain write, infrastructure failure or possible delivery must not cause another send. The offline rehearsal injects a conflict on 2:43 with 2:112 next in the fixture. The test uses synthetic media and simulated delivery.
