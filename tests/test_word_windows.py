"""Read 92 window correction is opt-in and never clips a neighbor."""
import json
from pathlib import Path
import unittest

from engine.audio import AyahTiming
from engine import word_windows
from scripts.build_word_windows import boundary, recording_end, verified_edge


class WordWindowTests(unittest.TestCase):
    def test_last_word_has_no_audio_beyond_verified_eof(self):
        self.assertEqual(recording_end(3200, 3189), 3189)
        self.assertEqual(recording_end(3200, 3380), 3200)
        self.assertIsNone(recording_end(3200, 3179))

    def test_confirm_edge_only_with_same_order_and_consistent_acoustics(self):
        rows = [[1, 200, 820, 0.39], [2, 820, 990, 0.88]]
        retry = [[1, 180, 810, 0.75], [2, 810, 950, 0.7]]
        self.assertEqual(verified_edge(rows, retry, 0), [1, 200, 820, 0.75])
        for bad in ([1, 10, 810, 0.8], [1, 200, 810, 0.48], [2, 200, 810, 0.8]):
            self.assertEqual(verified_edge(rows, [bad, retry[1]], 0), rows[0])
        self.assertEqual(verified_edge(rows, retry[:1], 0), rows[0])
        self.assertEqual(verified_edge(rows, "order", 0), rows[0])

    def test_only_exact_confident_neighbors(self):
        left = [5, 800, 900, 0.9]
        right = [1, 900, 1100, 0.9]
        self.assertEqual(boundary(left, right), (900, 900))
        self.assertIsNone(boundary(left, [1, 899, 1100, 0.9]))
        self.assertIsNone(boundary(left, [1, 900, 1100, 0.1]))
        self.assertIsNone(boundary(left, [2, 900, 1100, 0.9]))

    def test_pair_uses_same_actual_boundary_before_duration_selection(self):
        pair = (AyahTiming(2, 52, 1004620, 1014160), AyahTiming(2, 53, 1014160, 1022060))
        result = word_windows.adjust_timings(2, pair)
        self.assertEqual(result[0].end_ms, 1013800)
        self.assertEqual(result[1].start_ms, 1013800)
        self.assertEqual(result[1].end_ms, 1022320)
        self.assertEqual(pair[0].end_ms, 1014160)
        with self.assertRaises(ValueError):
            word_windows.adjust_timings(2, (AyahTiming(2, 53, 1014161, 1022060),))

    def test_opening_and_pilot_are_unchanged(self):
        for row in (AyahTiming(1, 1, 300, 3240), AyahTiming(2, 177, 3807120, 3874900)):
            self.assertEqual(word_windows.adjust_timings(row.surah_number, (row,)), (row,))

    def test_changed_catalog_edges_cover_events_without_changing_text(self):
        records = json.loads((Path(__file__).parents[1] / "engine/word_catalog.json").read_bytes())
        count = 0
        for key, row in records.items():
            adjusted = word_windows.adjust_record(key, row)
            if adjusted == row:
                continue
            self.assertEqual(adjusted["events"], row["events"])
            self.assertEqual(adjusted["source"]["ar"], row["source"]["ar"])
            for index, edge in ((0, "start"), (-1, "end")):
                if adjusted["source"][edge] != row["source"][edge]:
                    actual = adjusted["source"][edge]
                    expected = row["events"][index][1 if index == 0 else 2]
                    from scripts.build_word_windows import PAUSE_ONSETS, REVIEWED_TRANSITIONS
                    surah, number = map(int, key.split(":"))
                    following = f"{surah}:{number + (index == -1)}"
                    if following in REVIEWED_TRANSITIONS:
                        label, onsets, split = REVIEWED_TRANSITIONS[following]
                        before = f"{surah}:{int(following.split(':')[1]) - 1}"
                        self.assertEqual(expected, label)
                        self.assertEqual(actual, split)
                        self.assertEqual(actual, word_windows._windows()[following][2])
                        self.assertEqual(actual, word_windows._windows()[before][3])
                        self.assertTrue(60 <= min(onsets)-split <= 160)
                    elif following in PAUSE_ONSETS:
                        before = f"{surah}:{int(following.split(':')[1]) - 1}"
                        self.assertEqual(actual, word_windows._windows()[following][2])
                        self.assertEqual(actual, word_windows._windows()[before][3])
                        for onset in PAUSE_ONSETS[following]:
                            self.assertTrue(80 <= onset - actual <= 180, following)
                        self.assertTrue(0 < expected - actual <= 380, key)
                    elif index == -1 and actual != expected:
                        from engine.audio import STANDARD_SURAH_AYAH_COUNTS
                        surah, number = map(int, key.split(":"))
                        self.assertEqual(number, STANDARD_SURAH_AYAH_COUNTS[surah])
                        self.assertLessEqual(actual, expected)
                        self.assertLessEqual(expected - actual, 20)
                    else:
                        self.assertEqual(actual, expected)
            count += 1
        self.assertGreater(count, 100)

    def test_supplement_needs_both_contexts_and_same_order(self):
        from scripts.build_word_windows import corroborated_edge
        rows = [[1, 200, 820, 0.39], [2, 820, 990, 0.88]]
        near = [[1, 180, 810, 0.75], [2, 810, 950, 0.7]]
        close = [[1, 210, 810, 0.61], [2, 810, 950, 0.7]]
        self.assertEqual(corroborated_edge(rows, None, [near, close], 0), [1, 200, 820, .61])
        for context in ([near], [near, rows], [near, close[:1]],
                        [near, [[1, 10, 810, .99], close[1]]]):
            self.assertEqual(corroborated_edge(rows, None, context, 0), rows[0])
        self.assertEqual(corroborated_edge(rows, "order", [near, close], 0), rows[0])

    def test_missing_voice_metadata_requires_audio_at_file_start(self):
        from scripts.build_word_windows import direct_opening
        from unittest.mock import patch
        rows = [[1, 40, 360, .98], [2, 360, 600, .99]]
        with patch("scripts.build_word_windows.opening_samples", return_value=[0]*640 + [2000]*5120):
            self.assertTrue(direct_opening(rows, rows, None, None))
            self.assertFalse(direct_opening(rows, "order", None, None))
            self.assertFalse(direct_opening(rows, [[1, 180, 370, .99], rows[1]], None, None))
        with patch("scripts.build_word_windows.opening_samples", return_value=[1000]*5760):
            self.assertFalse(direct_opening(rows, rows, None, None))

    def test_short_openings_keep_the_original_first_word(self):
        for surah, expected in ((112, 40), (113, 0)):
            rows = json.loads((Path(__file__).parents[1] / "engine/word_catalog.json").read_bytes())
            key = f"{surah}:1"
            item = word_windows.adjust_record(key, rows[key])
            self.assertEqual(item["source"]["start"], expected)
            self.assertEqual(item["events"][0][1], expected)

    def test_supplement_requires_mutual_agreement_on_both_edges(self):
        from scripts.build_word_windows import corroborated_edge
        rows = [[1, 200, 820, .39]]
        for a, b in (([1, 80, 820, .9], [1, 320, 820, .9]),
                     ([1, 200, 700, .9], [1, 200, 940, .9])):
            self.assertEqual(corroborated_edge(rows, None, [[a], [b]], 0), rows[0])

    def test_reviewed_onsets_keep_weak_scores_and_exact_neighbors(self):
        from scripts.build_word_windows import reviewed_onset
        left = [18, 950760, 951840, .363]
        right = [1, 951840, 952560, .62]
        quiet_then_voice = [500] * 2880 + [4200] * 1600
        self.assertTrue(reviewed_onset(left, right, 951860, quiet_then_voice))
        self.assertIsNone(boundary(left, right))
        for bad in ([1, 951839, 952560, .62], [1, 951840, 952560, .45],
                    [2, 951840, 952560, .62]):
            self.assertFalse(reviewed_onset(left, bad, 951860, quiet_then_voice))
        for onset in (951820, 951900):
            self.assertFalse(reviewed_onset(left, right, onset, quiet_then_voice))
        for bad in ([500] * 4480, [4200] * 4480, quiet_then_voice[:-1],
                    [500] * 2560 + [4200] * 1920):
            self.assertFalse(reviewed_onset(left, right, 951860, bad))

    def test_independent_recording_windows(self):
        for key, expected in (("8:53", (927360, 951840)), ("10:109", (2162320, 2177960))):
            records = json.loads((Path(__file__).parents[1] / "engine/word_catalog.json").read_bytes())
            source = word_windows.adjust_record(key, records[key])["source"]
            self.assertEqual((source["start"], source["end"]), expected)
            self.assertEqual(records[key]["events"][0][1], expected[0])
            self.assertEqual(records[key]["events"][-1][2], expected[1])
        self.assertEqual(word_windows._windows()["8:52"][3], 927360)
        self.assertEqual(word_windows._windows()["8:54"][2], 951840)
        self.assertEqual(word_windows._windows()["10:108"][3], 2162320)

    def test_short_pauses_protect_tails_and_require_quiet_audio(self):
        from scripts.build_word_windows import short_transition
        windows = word_windows._windows()
        for prior, key, label, split, half in (("3:17", "3:18", 382800, 382725, 25),
                                                ("33:35", "33:36", 723480, 723370, 50)):
            self.assertEqual(windows[prior][3], split)
            self.assertEqual(windows[key][2], split)
            args = ([1, label, label+500, .8], [5, label-500, label, .8],
                    label, (label, label), split, half)
            pcm = [500]*(half*32) + [5000]*(5120-half*32)
            self.assertEqual(short_transition(*args, pcm), split)
            for bad in ([500]*5120, [5000]*5120, pcm[:-1]):
                with self.assertRaises(ValueError):
                    short_transition(*args, bad)

    def test_repeated_opening_keeps_first_syllable(self):
        windows = word_windows._windows()
        self.assertEqual(windows["7:48"][3], 1039600)
        self.assertEqual(windows["7:49"][2:], [1039600, 1074460])

    def test_paired_pause_requires_quiet_audio_and_matching_decodes(self):
        from scripts.build_word_windows import pause_boundary
        sample = [500] * 2560 + [4400] * 2560
        self.assertEqual(pause_boundary(2000, 2040, (2000, 2020), sample), 1860)
        for left, onsets, pcm in [(2140, (2000, 2020), sample), (2040, (2000, 2100), sample),
                                  (2040, (2000, 2020), [4500] * 5120),
                                  (2040, (2000, 2020), [500] * 5120)]:
            with self.assertRaises(ValueError):
                pause_boundary(2000, left, onsets, pcm)

    def test_pause_between_two_similar_verses_preserves_both_starts(self):
        pair = (AyahTiming(94, 5, 13440, 16632), AyahTiming(94, 6, 16632, 20412))
        left, right = word_windows.adjust_timings(94, pair)
        self.assertEqual((left.start_ms, left.end_ms, right.start_ms), (12900, 15980, 15980))
        self.assertLess(right.start_ms, 16120)

    def test_complete_recording_and_delayed_vowels(self):
        for key, end in (("17:111", 1801587), ("80:26", 104120), ("87:3", 7580)):
            original = word_windows._windows()[key]
            self.assertEqual(original[3], end)
            self.assertGreater(end, original[1])

    def test_displaced_label_requires_the_reviewed_pause_and_speech(self):
        from scripts.build_word_windows import reviewed_transition
        args = ([1, 387600, 389120, .88], [7, 387080, 387600, .8],
                387600, (388400, 388400), 388260)
        self.assertEqual(reviewed_transition(*args, [500]*3200 + [5000]*1920), 388260)
        for pcm in ([500]*5120, [5000]*5120, [500]*5119):
            with self.assertRaises(ValueError):
                reviewed_transition(*args, pcm)
