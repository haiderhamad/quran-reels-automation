"""Network-free hosted smoke tests with the existing licensed dashboard sample."""
import json
from dataclasses import replace
from pathlib import Path
import unittest

from engine import catalog_sync
from engine.renderer import (RenderAyah, RenderConfig, RenderError, RenderRequest,
                             RenderTranslation, preflight_subtitle_layout, generate_ass_subtitles)

ROOT = Path(__file__).resolve().parents[1]


class CatalogSyncTests(unittest.TestCase):
    def setUp(self):
        item = json.loads((ROOT / "apps/dashboard/scripts/assets/preview-samples.json").read_text())[0]
        self.assertEqual(item["verse"], "2:52")
        source = catalog_sync.record("2:52")["source"]
        tr = tuple(RenderTranslation(lang, item[lang], item["footnotes"][lang], key, version)
                   for lang, key, version in (("en", "english_rwwad", "1.0.19"),
                                              ("de", "german_rwwad", "1.0.15")))
        self.ayah = RenderAyah(2, 52, item["arabic"], item["en"], "", source["start"], source["end"],
                               translations=tr)
        self.req = RenderRequest(2, "البقرة", "Al-Baqarah", (self.ayah,), "", (), "")
        self.cfg = RenderConfig(word_sync_catalog=True, fonts_dir=str(ROOT/"assets/fonts"))

    def test_ctc_repair_keeps_original_window_order_and_internal_edges(self):
        raw = json.loads((ROOT / "engine/word_catalog.json").read_text())
        proof = json.loads((ROOT / "engine/word_ctc.json").read_text())
        self.assertIn("26:109", proof)
        for key in proof:
            original = raw[key]
            result = catalog_sync.record(key)
            source = original["source"]
            pause_ends = {"16:96": 1610020, "25:20": 315820}
            self.assertEqual(dict(source, end=pause_ends.get(key, source["end"])), result["source"])
            self.assertEqual([x[0] for x in original["events"]], [x[0] for x in result["events"]])
            self.assertEqual([x[1] for x in original["events"][1:]],
                             [x[1] for x in result["events"][1:]])
            self.assertEqual([x[2] for x in original["events"][:-1]],
                             [x[2] for x in result["events"][:-1]])
            self.assertFalse(result.get("order_conflict"))

    def test_ctc_disagreement_or_weak_support_fails_closed(self):
        from engine import word_sync as ws
        original = json.loads((ROOT / "engine/word_catalog.json").read_text())["26:109"]
        for bad in ([1, 799900, 802100, .98], [1, 799260, 802100, .3],
                    [1, 799260, 802400, .98], [2, 799260, 802100, .98]):
            with self.assertRaises(ws.SyncError):
                catalog_sync._ctc_events(original, [[[1, 799260, 802100, .97], bad]])

    def test_native_preflight_without_audio_and_final_audio_guard(self):
        report = preflight_subtitle_layout(self.req, self.cfg)
        self.assertGreaterEqual(len(report.panels), 8)
        self.assertTrue(all(1 <= p.arabic_lines <= 2 for p in report.panels))
        for path in ("", __file__):
            with self.assertRaisesRegex(RenderError, "recording"):
                generate_ass_subtitles(replace(self.req, surah_audio_path=path), self.cfg)

    def test_identity_and_missing_records(self):
        with self.assertRaises(RenderError):
            preflight_subtitle_layout(replace(self.req, ayahs=(replace(
                self.ayah, translations=(replace(self.ayah.translations[0], text="changed"),)),)), self.cfg)
        with self.assertRaises(ValueError):
            catalog_sync.record("0:0")
        with self.assertRaises(RenderError):
            preflight_subtitle_layout(self.req, replace(self.cfg, word_sync_preview=True))

    def test_entire_frozen_inventory_offline(self):
        from engine.calm_reels_scope import CATALOG_FILE
        from engine.word_sync import _check_rows
        keys = {v["key"] for v in json.loads(CATALOG_FILE.read_bytes())["ayahs"]}
        timings = catalog_sync._load("word_catalog.json", catalog_sync.SOURCE_HASH)
        texts = catalog_sync._load("word_translation_hashes.json", catalog_sync.TEXT_HASH)
        self.assertEqual(keys, set(timings))
        self.assertEqual(keys, set(texts))
        self.assertEqual(len(keys), 2209)
        rechecks = catalog_sync._load("word_rechecks.json", catalog_sync.RECHECK_HASH)
        self.assertEqual(len(rechecks), 18)
        for key, retry in rechecks.items():
            _check_rows(retry)
            self.assertEqual([r[0] for r in retry], [r[0] for r in timings[key]["events"]])
            self.assertEqual(catalog_sync.record(key)["retry"], retry)
        for key, row in timings.items():
            self.assertEqual(row["source"]["verse"], key)
            _check_rows(row["events"])
            self.assertEqual(len(texts[key]), 2)
            self.assertRegex(row["audio_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(sum(len(row["events"]) for row in timings.values()), 29125)

    def test_timing_refusal_keeps_candidate_identity(self):
        from engine.word_sync import TimingRefusal, catalog_timeline
        from copy import deepcopy
        data = deepcopy(catalog_sync.record("2:52"))
        data["events"][0][3] = 0.1
        with self.assertRaises(TimingRefusal) as error:
            catalog_timeline(self.ayah, data)
        self.assertEqual((error.exception.verse_key, error.exception.issue), ("2:52", "weak"))

    def test_preview_tool_accepts_catalog_without_pilot_permissions(self):
        from scripts.preview_word_sync import review_ayah
        self.assertEqual(self.ayah, review_ayah(52, self.ayah.arabic_text, self.ayah.translations, surah=2))
        with self.assertRaises(ValueError):
            review_ayah(52, self.ayah.arabic_text, self.ayah.translations, surah=3)

    def test_worker_keeps_verified_catalog_evidence(self):
        from engine.main import _catalog_evidence
        report = preflight_subtitle_layout(self.req, self.cfg)
        evidence = _catalog_evidence(self.req.ayahs, report)
        self.assertEqual(evidence[0]["subtitle_mode"], "CATALOG_WORD_SYNC")
        self.assertEqual(evidence[0]["timing_bundle_sha256"], catalog_sync.TIMING_HASH)
        with self.assertRaises(ValueError):
            _catalog_evidence(self.req.ayahs, replace(report, ayahs=()))

    def test_line_refusal_has_measured_evidence(self):
        from engine.renderer import SubtitlePreflightError
        from unittest.mock import patch
        # Exercise the original unsplit fallback. Both approved 2:52 phrases now fit one line.
        cfg = replace(self.cfg, subtitle_config=replace(self.cfg.subtitle_config, translation_max_lines=1))
        whole = dict(catalog_sync.record("2:52"), phrases={})
        with patch.object(catalog_sync, "record", return_value=whole), self.assertRaises(SubtitlePreflightError) as caught:
            preflight_subtitle_layout(self.req, cfg)
        self.assertEqual(caught.exception.language, "en")
        self.assertGreater(caught.exception.required_lines, 1)

    def test_recheck_targets_only_matching_weak_records(self):
        from scripts.recheck_word_timings import weak_records
        rows = weak_records(2)
        self.assertIn("125", rows)
        self.assertNotIn("52", rows)
        for n, row in rows.items():
            self.assertEqual(row["source"]["verse"], "2:" + n)
            self.assertTrue(any(event[3] < .5 for event in row["events"]))
        with self.assertRaises(ValueError):
            weak_records(0)

    def test_ubuntu_smoke_paints_moving_highlight_without_secrets(self):
        import subprocess
        import tempfile
        from engine.renderer import _build_ass_subtitles, resolve_ffmpeg_binary
        from PIL import Image, ImageChops
        ass, _ = _build_ass_subtitles(self.req, self.cfg, ffmpeg_bin=None, preflight_only=True)
        positions = []
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "clock.ass").write_text(ass, encoding="utf-8")
            for cue in [c for c in catalog_sync.cues(self.ayah) if c.word is not None][:2]:
                ms = (cue.start + cue.end) // 2 - self.ayah.start_ms
                result = subprocess.run([
                    resolve_ffmpeg_binary(), "-loglevel", "error", "-f", "lavfi", "-i",
                    f"color=black:s={self.cfg.width}x{self.cfg.height}:r=100",
                    "-vf", f"setpts=PTS+{ms}/1000/TB,ass=clock.ass:fontsdir={self.cfg.fonts_dir}",
                    "-frames:v", "1", "-threads", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
                ], cwd=folder, stdout=subprocess.PIPE, check=True)
                frame = Image.frombytes("RGB", (self.cfg.width, self.cfg.height), result.stdout)
                _, green, blue = frame.split()
                bounds = ImageChops.subtract(green, blue).point(lambda v: 255 if v > 50 else 0).getbbox()
                self.assertIsNotNone(bounds)
                positions.append(bounds)
        self.assertNotEqual(positions[0], positions[1])

    def test_phrase_maps_are_independent_and_lossless(self):
        cues = catalog_sync.cues(self.ayah)
        for i, t in enumerate(self.ayah.translations):
            chunks = list(dict.fromkeys(c.texts[i] for c in cues))
            self.assertEqual(len(chunks), 2)
            self.assertEqual(" ".join(chunks), t.text)
        self.assertEqual(cues[-1].texts, ("so that you may be grateful.", "auf dass ihr dankbar wäret."))
        self.assertEqual(catalog_sync.scope(self.ayah), "phrase")
        self.assertEqual(cues[0].start, catalog_sync.record("2:52")["events"][0][1])
        self.assertEqual(cues[-1].end, self.ayah.end_ms)

    def test_second_pass_and_meaning_maps_are_bound_to_actual_word_positions(self):
        from engine.word_sync import _check_rows
        retries = catalog_sync._load("word_acoustics.json", catalog_sync.EXTRA_HASH)
        self.assertEqual(len(retries), 615)
        self.assertEqual(sum(r == "order" for r in retries.values()), 22)
        for key, retry in retries.items():
            item = catalog_sync.record(key)
            if retry == "order":
                self.assertTrue(item["order_conflict"])
                continue
            _check_rows(retry)
            self.assertEqual([r[0] for r in item["events"]], [r[0] for r in retry])
        maps = catalog_sync._load("word_phrases.json", catalog_sync.MEANING_HASH)
        for key, mapping in maps.items():
            self.assertTrue(mapping and set(mapping) <= {"en", "de"})
            positions = {e[0] for e in catalog_sync.record(key)["events"]}
            for spans in mapping.values():
                self.assertEqual(spans[0][0], 1)
                self.assertGreater(len(spans), 1)
                previous = (0, 0)
                for pos, end in spans:
                    self.assertIn(pos, positions)
                    self.assertGreater(pos, previous[0])
                    self.assertGreater(end, previous[1])
                    previous = (pos, end)

    def test_native_overflow_regressions_have_bilingual_anchors(self):
        # Individually identified at the 50px review profile, including note-heavy verses.
        affected = ("24:61 24:31 33:50 2:233 22:5 2:187 2:259 4:23 5:6 2:229 33:37 "
                    "65:11 2:283 18:57 24:22 22:34 7:75 7:151").split()
        for key in affected:
            with self.subTest(key=key):
                item = catalog_sync.record(key)
                for language in ("en", "de"):
                    self.assertGreater(len(item["phrases"].get(language, [])), 1)
        self.assertEqual(catalog_sync.record("2:255")["phrases"]["de"][1], [8, 18])
        self.assertEqual(catalog_sync.record("2:255")["phrases"]["en"][1], [8, 19])

    def test_twenty_second_readings_have_bilingual_maps_except_one_intact_clause(self):
        records = catalog_sync._load("word_catalog.json", catalog_sync.SOURCE_HASH)
        checked = 0
        for key in records:
            item = catalog_sync.record(key)
            source = item["source"]
            if source["end"] - source["start"] < 20000:
                continue
            if key == "19:93":
                # Keep the negation with its exception in both languages.
                self.assertEqual(item["phrases"], {})
                continue
            checked += 1
            maps = catalog_sync.word_sync.sample(177) if key == "2:177" else item["phrases"]
            for language in ("en", "de"):
                self.assertGreater(len(maps.get(language, [])), 1, (key, language))
        self.assertEqual(checked, 562)

    def test_repeated_speech_replays_translation_without_repeating_the_text_source(self):
        from engine.word_sync import segment_events, translated_spans
        item = catalog_sync.record("27:18")
        rows = segment_events(item["segments"], item["source"])
        for language, size, intro in (("en", 27, "9 10 11"), ("de", 31, "7 8 9")):
            text = " ".join(str(i) for i in range(1, size+1))
            chunks = translated_spans(text, item["phrases"][language], 19)
            self.assertEqual(" ".join(chunks.values()), text)
            self.assertEqual([chunks[p] for p, *_ in rows if p == 7], [intro]*3)
        self.assertEqual(catalog_sync.record("9:18")["phrases"]["de"][-1], [18, 35])

    def test_catalog_clock_replay_with_synthetic_tokens(self):
        # Exercise page changes on hosted runners without distributing the editions.
        from collections import Counter
        from itertools import groupby
        from engine import word_sync as ws
        records = catalog_sync._load("word_catalog.json", catalog_sync.SOURCE_HASH)
        self.assertEqual(len(records), 2209)
        outcomes = Counter()
        for key in records:
            if key == "2:177":
                # The pilot has separate checks and requires its original text.
                self.assertEqual(catalog_sync.record(key)["events"], ws.sample(177)["events"])
                continue
            item = catalog_sync.record(key)
            source = item["source"]
            s, n = map(int, key.split(":"))
            words = max(row[0] for row in item["events"])
            translations = tuple(
                replace(t, text=" ".join(map(str, range(item["phrases"].get(t.language, [[1, 1]])[-1][1]))))
                for t in self.ayah.translations
            )
            ayah = RenderAyah(s, n, " ".join(["ب"] * words), translations[0].text, "",
                              source["start"], source["end"], translations=translations)
            fixture = dict(item, source=dict(source, ar=ws.source_identity(ayah)["ar"]))
            try:
                cues = ws.catalog_timeline(ayah, fixture)
            except ws.TimingRefusal as exc:
                self.assertNotIn("segments", item, key)
                self.assertNotIn("confirmation", item, key)
                outcomes[exc.issue] += 1
            else:
                # A reciter restarting mid-phrase must not flash a previous
                # translation for one second. Count continuous text across cues.
                for index, translation in enumerate(ayah.ordered_translations):
                    if translation.language not in item["phrases"]:
                        continue
                    for _, group in groupby(cues, key=lambda cue: cue.texts[index]):
                        run = list(group)
                        self.assertGreaterEqual(run[-1].end - run[0].start, 1500, (key, translation.language))
                if "segments" in item:
                    events = ws.segment_events(item["segments"], source)
                    self.assertEqual([c.start for c in cues if c.word is not None],
                                     [row[1] for row in events], key)
                self.assertTrue(all(a.end == b.start for a, b in zip(cues, cues[1:])), key)
                self.assertEqual(cues[-1].end, ayah.end_ms, key)
                if "confirmation" in item:
                    highlighted = {cue.start for cue in cues if cue.word is not None}
                    for context in item["confirmation"]["contexts"].values():
                        for original, row in zip(item["events"], context, strict=True):
                            if original[1] in highlighted:
                                self.assertGreaterEqual(row[3], ws.MIN_CONFIDENCE, key)
                outcomes["pass"] += 1
        self.assertEqual(outcomes, {"pass": 2208})

    def test_closing_recheck_keeps_audio_and_all_prior_events(self):
        from engine import word_sync as ws
        record = catalog_sync.record("10:22")
        proof = record["repetition"]
        events = ws.reviewed_closing(record, proof)
        self.assertEqual(record["source"]["end"], 539400)
        self.assertEqual(events[-1][2], 539680)
        self.assertEqual(events[:-1], record["events"][:-1])
        for bad in ([41, 537720, 539900, .99], [41, 537720, 539680, .5],
                    [41, 537720, 539350, .99], [40, 537720, 539680, .99]):
            with self.assertRaises(ws.SyncError):
                ws.reviewed_closing(record, dict(proof, closing=[proof["closing"][0], bad]))

    def test_segmented_readings_preserve_every_restart(self):
        from engine.word_sync import segment_events
        expected = {
            "2:278": [(4, 5), (6, 10)], "3:18": [(9, 10), (13, 16)],
            "7:43": [(17, 19), (29, 32), (33, 33)], "7:49": [(1, 7), (8, 9)],
            "7:96": [(1, 8), (7, 11), (13, 14)],
            "9:24": [(6, 6), (9, 9), (14, 14), (16, 19), (24, 24)],
            "24:31": [(26, 28), (34, 35), (48, 49)],
            "27:18": [(1, 8), (7, 8)],
            "33:35": [(6, 7), (10, 11), (14, 15), (18, 19), (21, 23)],
        }
        for key, restarts in expected.items():
            item = catalog_sync.record(key)
            source = item["source"]
            rows = segment_events(item["segments"], source)
            order = [row[0] for row in rows]
            self.assertEqual([(b, a) for a, b in zip(order, order[1:]) if b <= a], restarts, key)
            self.assertEqual(order[-1], max(row[0] for row in item["events"]))
            self.assertEqual(rows[-1][2], source["end"])
            if key == "27:18":
                self.assertEqual(order.count(7), 3)
                self.assertEqual(order.count(8), 3)

    def test_segmented_readings_require_complete_stable_contexts(self):
        from copy import deepcopy
        from engine.word_sync import segment_events, SyncError
        item = catalog_sync.record("27:18")
        for change in (
            lambda s: s[1][3].pop(),
            lambda s: s[0][3][0].pop(),
            lambda s: s[0][3][0].__setitem__(0, item["source"]["start"] - 1),
            lambda s: s[0][3][1].__setitem__(1, s[0][3][1][0] + 41),
            lambda s: s[1].__setitem__(0, 10),
            lambda s: s.pop(),
        ):
            segments = deepcopy(item["segments"])
            change(segments)
            with self.assertRaises(SyncError):
                segment_events(segments, item["source"])

    def test_incomplete_ant_alignment_is_not_used_for_confirmation(self):
        record = catalog_sync.record("27:18")
        self.assertNotIn("confirmation", record)
        self.assertLess(record["events"][0][3], catalog_sync.word_sync.MIN_CONFIDENCE)

    def test_two_repeated_phrases_need_both_copies_and_stable_edges(self):
        import copy
        from engine import word_sync as ws
        record = catalog_sync.record("9:129")
        proof = record["repetition"]
        events, _ = ws.reviewed_repeat(record["events"], proof)
        self.assertEqual([x[0] for x in events], [1, 2] + [3, 4, 5]*2 + [6, 7, 8, 9]
                         + [10, 11]*2 + [12, 13, 14, 15])
        self.assertEqual(events[0], record["events"][0])
        self.assertEqual(events[-1], record["events"][-1])
        for bad in ([[3, 5], [5, 11]], [[3, 5]], [[3, 5], [10, 12]]):
            with self.assertRaises(ws.SyncError):
                ws.reviewed_repeat(record["events"], dict(proof, spans=bad))
        broken = copy.deepcopy(proof)
        next(iter(broken["contexts"].values()))[5][0] = 4
        with self.assertRaises(ws.SyncError):
            ws.reviewed_repeat(record["events"], broken)

    def test_reviewed_opening_needs_two_agreeing_acoustic_contexts(self):
        from engine import word_sync as ws
        record = catalog_sync.record("59:10")
        proof = record["confirmation"]
        events = ws.reviewed_opening(record, proof)
        self.assertEqual(events[0][1], 241540)
        self.assertEqual(events[1:], record["events"][1:])
        self.assertEqual(events[0][2], record["events"][0][2])
        for wrong in ([241540, 241700], [241640, 241640], [240840, 240840]):
            with self.assertRaises(ws.SyncError):
                ws.reviewed_opening(record, dict(proof, opening=wrong))

    def test_repeated_openings_retain_both_readings(self):
        for key, width, attempts, matching in (("50:28", 4, 44, 26), ("27:26", 5, 28, 28)):
            record = catalog_sync.record(key)
            proof = record["confirmation"]
            self.assertEqual((proof["attempts"], proof["matching"]), (attempts, matching))
            for rows in [record["events"], *proof["contexts"].values()]:
                self.assertEqual([r[0] for r in rows[:2*width]], list(range(1, width+1)) * 2)
        self.assertTrue(catalog_sync.record("3:18")["order_conflict"])

    def test_reviewed_repetition_restores_both_readings_and_preserves_window(self):
        from engine import word_sync as ws
        record = catalog_sync.record("45:23")
        evidence = record["repetition"]
        rows, retry = ws.reviewed_repeat(record["events"], evidence)
        self.assertEqual([r[0] for r in rows[5:13]], [6, 7, 8, 9] * 2)
        self.assertEqual(rows[9][1], 339320)
        self.assertEqual(rows[0], record["events"][0])
        self.assertEqual(rows[-1], record["events"][-1])
        self.assertEqual(len(retry), len(rows))
        import copy
        for change in ("majority", "order", "drift", "edge", "outside"):
            bad = copy.deepcopy(evidence)
            first, second = bad["contexts"].values()
            if change == "majority":
                bad["matching"] = bad["attempts"] // 2
            elif change == "outside":
                second[0][1] += 200
            elif change == "order":
                second[9][0] = 8
            elif change == "drift":
                second[9][1] += 200
            else:
                first[5][1] += 60
            with self.assertRaises(ws.SyncError):
                ws.reviewed_repeat(record["events"], bad)
