"""Word timing, source identity and independent display clocks."""
import unittest
from dataclasses import replace
from pathlib import Path

from engine.renderer import RenderAyah, RenderTranslation, RenderConfig, RenderError
from engine import word_sync as ws


class WordSyncTests(unittest.TestCase):
    def setUp(self):
        self.ayah = RenderAyah(2, 177, "۞ أ ب ۖ ج د", "one two three", "", 1000, 6200, (
            RenderTranslation("en", "one two three", "", "english_rwwad", "1.0.19"),
            RenderTranslation("de", "eins zwei drei", "", "german_rwwad", "1.0.15")))
        self.data = dict(source=ws.source_identity(self.ayah), ar=[1, 3], en=[[1, 1], [3, 3]],
                         de=[[1, 2], [4, 3]], events=[
                             [1, 1200, 2000, .8], [2, 2000, 2800, .8],
                             [1, 3000, 3800, .9], [2, 3800, 4600, .9],
                             [3, 4600, 5400, .9], [4, 5400, 6400, .9]])

    def test_repeat_and_independent_changes(self):
        cues = ws.timeline(self.ayah, self.data)
        self.assertEqual([x.word for x in cues], [0, 1, None, 0, 1, 0, 1])
        self.assertEqual(cues[1].arabic, ("۞ أ", "ب ۖ"))
        self.assertEqual(cues[-1].end, 6200)
        self.assertEqual(cues[-2].texts, ("two three", "eins zwei"))
        self.assertEqual(cues[-1].texts, ("two three", "drei"))
        self.assertEqual(cues[3].start, 3000)

    def test_second_check_scopes_missing_highlight(self):
        self.data["events"][1][3] = .2
        with self.assertRaises(ws.SyncError):
            ws.timeline(self.ayah, self.data)
        self.data["retry"] = [row.copy() for row in self.data["events"]]
        cues = ws.timeline(self.ayah, self.data)
        self.assertTrue(all(c.word is None for c in cues[:-2]))
        self.assertEqual(cues[-2].word, 0)
        self.data["retry"][1][3] = .9
        self.assertEqual(ws.timeline(self.ayah, self.data)[1].word, 1)

    def test_reject_unsafe_data(self):
        for bad in (dict(source={}), dict(ar=[2]), dict(en=[[1, 2]]),
                    dict(de=[[1, 3], [3, 1]]), dict(events=self.data["events"][:-1]),
                    dict(events=self.data["events"][::-1])):
            with self.subTest(bad=bad), self.assertRaises(ws.SyncError):
                ws.timeline(self.ayah, self.data | bad)
        for changed in (replace(self.ayah, start_ms=900), replace(self.ayah, arabic_text="أ ب ج د"),
                        replace(self.ayah, translations=(replace(self.ayah.translations[0], footnotes="!"),))):
            with self.assertRaises(ws.SyncError):
                ws.timeline(changed, self.data)

    def test_pinned_sample_and_window(self):
        record = ws.sample(177)
        self.assertEqual(len(record["events"]), 56)
        self.assertEqual([v[0] for v in record["events"][12:14]], [13, 9])
        self.assertEqual(record["events"][13][1] - record["source"]["start"], 13800)
        with self.assertRaises(ws.SyncError):
            ws.verify_audio(Path(__file__))

    def test_renderer_requires_explicit_preview_and_source(self):
        from engine.renderer import _select_measured_phrase_plan
        with self.assertRaises(RenderError):
            _select_measured_phrase_plan(self.ayah, RenderConfig(word_sync_preview=True),
                                         fonts_dir="", ffmpeg_bin="ffmpeg")

    def test_measurement_preserves_rtl_across_inline_ass_colour_runs(self):
        from engine.renderer import build_ass_text_probe
        ass = build_ass_text_probe("أ ب", font_name="Amiri Quran", font_size=140,
                                   video_width=1080, video_height=1920, margin_sides=80,
                                   normalize_arabic=False, word_bidi=True)
        self.assertIn(",80,80,0,-1\n", ass)

    def test_acoustic_evidence_is_pinned_and_same_order(self):
        data = ws.sample(125)
        self.assertLess(data["events"][12][3], .5)
        self.assertGreater(data["retry"][12][3], .5)
        with self.assertRaises(ws.SyncError):
            ws.sample(187)
        self.data["events"][0][3] = .2
        with self.assertRaises(ws.SyncError):
            ws.timeline(self.ayah, self.data | {"retry": self.data["events"]})

    def test_preview_tool_checks_sources_before_render(self):
        from scripts.preview_word_sync import review_ayah
        with self.assertRaises(ws.SyncError):
            review_ayah(177, "أ ب", self.ayah.translations)

    def test_run_request_never_accepts_review_permission(self):
        from engine.main import GenerationError, RunRequest
        with self.assertRaisesRegex(GenerationError, "OFFLINE_ONLY"):
            RunRequest(slot="test", render_config=RenderConfig(
                allow_unverified_alignment_preview=True, word_sync_preview=True))

    def test_keep_first_translation_off_during_recorded_lead(self):
        cues = ws.timeline(self.ayah, self.data)
        self.assertEqual(min(c.start for c in cues if c.texts), 1200)
        self.assertEqual(cues[-1].end, self.ayah.end_ms)

    def catalog_fixture(self):
        ayah = replace(self.ayah, surah_number=3, arabic_text="۞ أ ب ۖ ج د هـ ۩", end_ms=7300)
        source = ws.source_identity(ayah)
        return ayah, {
            "source": {k: source[k] for k in ("verse", "start", "end", "ar")},
            "events": self.data["events"] + [[5, 6500, 7200, .9]],
            "audio_sha256": "a" * 64,
        }

    def test_catalog_clock_keeps_whole_translations_and_exact_spoken_order(self):
        ayah, record = self.catalog_fixture()
        cues = ws.catalog_timeline(ayah, record)
        self.assertEqual([x.word for x in cues], [0, 1, None, 0, 1, 2, 3, None, 0, None])
        self.assertEqual(cues[0].arabic, ("۞ أ", "ب ۖ", "ج", "د"))
        self.assertEqual(cues[-1].arabic, ("هـ ۩",))
        self.assertEqual(cues[0].start, 1200)
        self.assertEqual(cues[-1].end, 7300)
        self.assertTrue(all(c.texts == ("one two three", "eins zwei drei") for c in cues))

    def test_catalog_rejects_stale_incomplete_or_malformed_timings(self):
        ayah, record = self.catalog_fixture()
        for bad in (dict(source={}), dict(audio_sha256="bad"), dict(events=[]),
                    dict(events=[[True, 1200, 2000, .8]] + record["events"][1:]),
                    dict(events=[[1, 1200, 2000, "0.8"]] + record["events"][1:]),
                    dict(events=[[]]), dict(events=record["events"][:-1]),
                    dict(retry=record["events"][:-1])):
            with self.subTest(bad=bad), self.assertRaises(ws.SyncError):
                ws.catalog_timeline(ayah, record | bad)
        with self.assertRaises(ws.SyncError):
            ws.catalog_timeline(replace(ayah, arabic_text="أ ب ج د هـ"), record)

    def test_catalog_recheck_cannot_guess_boundaries(self):
        ayah, record = self.catalog_fixture()
        record["events"][1][3] = .3
        with self.assertRaises(ws.SyncError):
            ws.catalog_timeline(ayah, record)
        record["retry"] = [row.copy() for row in record["events"]]
        self.assertIsNone(ws.catalog_timeline(ayah, record)[0].word)
        record["retry"][1][3] = .8
        self.assertEqual(ws.catalog_timeline(ayah, record)[1].word, 1)
        record["events"][-1][3] = .1
        record["retry"][-1][1] += 200
        with self.assertRaises(ws.SyncError):
            ws.catalog_timeline(ayah, record)

    def test_catalog_preserves_pinned_pilot_mapping_only_on_exact_match(self):
        from unittest.mock import patch
        record = {"source": self.data["source"], "events": self.data["events"],
                  "audio_sha256": ws.AUDIO_SHA256}
        with patch.object(ws, "sample", return_value=self.data):
            self.assertEqual(ws.catalog_timeline(self.ayah, record), ws.timeline(self.ayah, self.data))
            with self.assertRaises(ws.SyncError):
                ws.catalog_timeline(self.ayah, record | {"audio_sha256": "b" * 64})
            with self.assertRaises(ws.SyncError):
                ws.catalog_timeline(self.ayah, record | {"events": record["events"][:-1]})

    def test_catalog_repeat_into_middle_of_another_page_is_a_boundary(self):
        ayah, record = self.catalog_fixture()
        record["events"][-1:] = [[5, 6500, 6650, .9], [3, 6700, 6800, .2],
                                 [4, 6800, 6900, .8], [5, 6900, 7200, .9]]
        record["retry"] = [row.copy() for row in record["events"]]
        with self.assertRaisesRegex(ws.SyncError, "boundary"):
            ws.catalog_timeline(ayah, record)

    def test_acoustic_evidence_only_moves_a_visual_break(self):
        ayah, record = self.catalog_fixture()
        record["events"][-1][3] = .2
        record["retry"] = [row.copy() for row in record["events"]]
        record["adaptive_pages"] = True
        cues = ws.catalog_timeline(ayah, record)
        self.assertIsNone(cues[-1].word)
        self.assertEqual(cues[-1].arabic, ("د", "هـ ۩"))
        record["phrases"] = {"en": [[1, 2], [5, 3]]}
        with self.assertRaises(ws.TimingRefusal):
            ws.catalog_timeline(ayah, record)

    def test_conflicting_order_requires_two_confirmations_and_majority(self):
        from copy import deepcopy
        ayah, item = self.catalog_fixture()
        item["order_conflict"] = True
        first = deepcopy(item["events"])
        second = deepcopy(first)
        item["confirmation"] = {"attempts": 5, "matching": 4, "contexts": {"1000": first, "2000": second}}
        self.assertTrue(ws.catalog_timeline(ayah, item))
        for bad in ({"matching": 2}, {"contexts": {"1000": first}}, {"attempts": 3}):
            with self.assertRaises(ws.SyncError):
                ws.catalog_timeline(ayah, dict(item, confirmation=item["confirmation"] | bad))
        second[0][1] += 200
        with self.assertRaises(ws.SyncError):
            ws.catalog_timeline(ayah, item)
