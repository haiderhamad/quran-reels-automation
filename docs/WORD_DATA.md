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

The separate `word_rechecks.json` contains 18 accepted candidate arrays from a second local alignment of Read 92 surah 002 using [the pinned review tool](WORD_SYNC.md). The input bundle remains unchanged. Of 29 weak verses, two already had pilot checks. Seven additional candidates had doubtful boundaries, one exceeded its interval and one changed word order. None of those nine were promoted.

## Additional review data

A second batch checked the 615 remaining keys against 100 digest-matched recordings using the same pinned acoustic model. `word_acoustics.json` contains 593 matching-order arrays and 22 explicit order refusals. Original events remain immutable. A second check never authorizes an uncertain panel change. Some rehearsals switch off the highlight on a page containing an uncertain internal word.

To reproduce the window corrections, add `openings.csv` from the linked revision to the reconstruction directory. Supply the matching full-surah recordings named by three-digit number in the audio directory. Run `python3 -m scripts.build_word_windows /path/to/inputs /new/windows.json --audio-dir /path/to/audio`. Compare its printed digest to `WINDOW_HASH`. The generator validates the source and checks adjacent heard intervals, opening metadata and recording ends. It updates both sides of shared boundaries before duration selection. The worker combines the source, original rechecks, additional rechecks, window, phrase, confirmation, repetition and CTC digests in that order, hashing concatenated lowercase hex ASCII.

`word_phrases.json` stores only position pairs. Each pair is a one-based Arabic start and a cumulative target token count. The translation text and notes must match the pinned identities. The 2:177 mapping remains in the pilot file. Offline preparation compared both sides of candidate clause breaks using [multilingual MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42) and excluded mismatched anchors during review. A similarity score is not a guarantee of correct Quranic interpretation. No model or raw translation cache ships in these files.

## Follow-up acoustic evidence

The offline window builder reads two adjacent-context passes (3.2 and 4.8 second margins) from `word_edge_checks.json`. It retains the recording and overlap checks. For disputed word order or weak boundaries, `word_confirmations.json` stores the attempt count, matching order count and two corroborating alignments. A strict majority must agree on order. Both stored passes must preserve the original order, agree on onsets within 160 ms of each other and the original, and independently pass the timeline checks. The original word clock remains authoritative. Highlighting stays off wherever either check requests it.

Hosted tests replay 2,208 clocks with synthetic tokens and check the separate 2:177 pilot events. This structural check cannot validate language, recording identity or rendered fit across the full corpus. Those checks require the matching source assets.

## Repeated phrases

`word_repetitions.json` pins two alignment contexts for each of nine reviewed passages. The order must have a strict majority. Interior changes are restricted to reviewed spans. The repeat must contain the same consecutive word positions twice. Both contexts must meet the existing edges within 40 ms and agree on every internal boundary within 160 ms. All word onsets must agree within 160 ms across the corrected clock and both probes. The outer timestamps stay fixed. Low confidence within the repeated span mutes the page or refuses an uncertain turn. The original bundle is retained for comparison. The additional edge checks also require the two supporting probes to agree with one another.

## Independent CTC evidence

Offline review used [Quran recitation Wav2Vec2 ONNX](https://huggingface.co/mostafanewir70/quran-recitation-ctc-onnx/tree/f90650aac5d9dcff15230a19998c0027f45b33f1) (Apache-2.0, model_q4.onnx SHA-256 `9b17e04fdc2aef54720e62216a7c7ae7f55d27911ee7cd55253baa231845a587`). The worker needs neither model weights nor a service. Decode the matching recording at 16 kHz mono with normalized samples, greedy CTC and 20 ms frames. Compare a 2.4 s padded passage (16 s blocks with up to 2 s context) with the first 7.7 s or last 6 s plus 1.76 s of following context. These are two contexts of one independent model. Check words against the source before keeping numeric anchors. Character probabilities are model scores, not calibrated timing accuracy.

[Paired anchors](../engine/word_ctc.json) cover 31 linear clocks. Each row gives word position, onset, following onset and the lower of the two words' mean base-letter scores. Both contexts must reach 0.8 and agree within 40 ms. Keep internal edges within 160 ms of both readings and preserve the original internal timestamps. Only a verified opening or final transition may move. A following verse onset can bound the final visual event within the existing 500 ms tolerance. The CTC step never changes audio windows. The separate window builder also adjusts the ends of 16:96 and 25:20. Separate shared-boundary checks in the window builder cover 8:53 and 10:109. No CTC patch can override an order dispute.

## Reviewed pauses and repeated openings

The offline builder checks 33 standard transitions and six displaced transitions on the original recordings. Two Wav2Vec2 contexts must agree within 40 ms of each other and the following word. The builder checks 120 ms of low energy at or below -26 dBFS and a sustained rise of at least 9 dB near the onset. It moves both sides to one shared point in that pause. This can resolve overlapping model labels without discarding any intervening audio. It does not authorize splitting other overlaps. Opening metadata restores 20 ms at 64:1 and 100:1. The final 17:111 window runs to the verified recording end.

For 50:28, 26 of 44 alignment attempts support the repeated opening. For 27:26, all 28 support it. Two stored contexts per verse corroborate the original event sequence. The first four positions of 50:28 and the first five of 27:26 each occur twice. The whole-verse pass at 3:18 missed a restart. See the pause groups below.

## Multiple repetitions and misplaced edges

For 9:129, 32 of 60 contexts recovered both repeats (positions 3–5 and 10–11). The worker validates the complete sequence, including the words between repeats. Reviewed opening repairs require two independent-model onset estimates and two corroborating alignments. The original first interval must begin before the corrected recording window. For 10:22 the following onset at 539680 ms replaces a late visual label. The source audio still ends at 539400 ms after the final spoken word.

For six separately reviewed transitions, verify both the frozen shared label and a quiet 120 ms interval before the next independently detected onset. Replay both neighboring windows together. The original 27:18 alignment misses a third reading of positions 7–8. Successful encoding alone cannot validate spoken order.

## Pause groups

The [numeric segment file](../engine/word_segments.json) covers nine recordings with 341 spoken word occurrences. Whole-verse alignment merged restarts even across multiple attempts. Keep that evidence for comparison. For these keys only, listen to each passage, mark pauses and decode the groups freely with the pinned Wav2Vec2 model above. Use overlapping shorter windows for similar phrases in 24:31 (positions 23–49). Review word grouping against the recording, including joined words and stretched endings. Keep the original text. The model transcript is not a text source.

Each group stores the first and last canonical position, absolute stop in ms and one onset triple per position (0, 80 and 150 ms padding). These are three contexts of one model. Agreement measures stability, not absolute accuracy. The worker verifies the bundle digest, requires all three observations within 40 ms, uses their median and clears the highlight at a group stop until speech resumes. English and German follow their own anchors on every restart. The worker needs neither model weights nor inference services.

Two additional shared boundaries use shorter measured pauses. At 382725 ms between 3:17 and 3:18 the quiet interval spans 50 ms. At 723370 ms between 33:35 and 33:36 it spans 100 ms. Only these two labels allow this check, with identical paired onsets, 10 ms frames at or below -26 dBFS and a sustained rise. Moving the 7:48/49 boundary to 1039600 ms uses the standard 120 ms check. Neighboring windows share each split without deleting audio.
