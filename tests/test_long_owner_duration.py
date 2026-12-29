"""Offline checks for long Read 92 owner singletons."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from engine import catalog_sync
from engine.config import DurationConfig, VerseSelectionLimits
from engine.main import GenerationError, RunRequest
from engine.renderer import RenderConfig
from engine.verses import AyahTiming, VerseSelectionError, select_owner_v1_ayah_candidate


LONG_MS = {
    "2:187": 70240, "2:259": 70880, "4:23": 72240, "5:6": 73720, "10:24": 72740,
    "24:31": 101341, "22:5": 88460, "24:61": 78820, "33:50": 73900, "58:22": 78472,
}


class LongOwnerDurationTests(TestCase):
    def select(self, key, *, maximum=70, shift=0, **options):
        source = catalog_sync.record(key)["source"]
        row = AyahTiming(*map(int, key.split(":")), (source["start"] + shift) / 1000,
                         (source["end"] + shift) / 1000, "fixture", "translation")
        with patch("engine.calm_reels_cycle.require_owner_ayah_source", return_value=source["ar"]):
            return select_owner_v1_ayah_candidate(
                [row], key, duration_config=DurationConfig(10, maximum),
                limits=VerseSelectionLimits(), **options,
            )

    def test_default_refuses_all_long_windows(self):
        for key in LONG_MS:
            with self.subTest(key=key), self.assertRaisesRegex(VerseSelectionError, "OUT_OF_RANGE"):
                self.select(key)

    def test_exact_recording_windows_only(self):
        for key, duration in LONG_MS.items():
            with self.subTest(key=key):
                request = RunRequest(owner_ayah_key=key, owner_cycle_number=1,
                                     render_config=RenderConfig(word_sync_catalog=True),
                                     allow_long_owner_ayah=key != "24:31",
                                     allow_nur_31=key == "24:31")
                self.assertTrue(request.long_catalog_ayah_enabled)
                candidate = self.select(key, allow_long_catalog_ayah=True)
                self.assertEqual(len(candidate.records), 1)
                self.assertEqual(round(candidate.duration_seconds * 1000), duration)
                for kwargs in ({"maximum": 60}, {"shift": 1}):
                    with self.assertRaisesRegex(VerseSelectionError, "OUT_OF_RANGE"):
                        self.select(key, allow_long_catalog_ayah=True, **kwargs)

    def test_nur_permission_does_not_follow_the_alternate(self):
        request = RunRequest(owner_ayah_key="24:31", owner_cycle_number=1,
                             render_config=RenderConfig(word_sync_catalog=True), allow_nur_31=True)
        self.assertTrue(request.long_catalog_ayah_enabled)
        for key in LONG_MS.keys() - {"24:31"}:
            self.assertFalse(replace(request, owner_ayah_key=key).long_catalog_ayah_enabled)
        self.assertFalse(replace(request, allow_nur_31=False,
                                 allow_long_owner_ayah=True).long_catalog_ayah_enabled)
        self.assertFalse(replace(request, render_config=RenderConfig()).long_catalog_ayah_enabled)
        with self.assertRaisesRegex(GenerationError, "REVIEW_IDENTITY_INVALID"):
            replace(request, owner_reviewed_ayah_keys=("24:31", "24:32"))

    def test_nur_requires_pinned_edges_even_if_catalog_changes(self):
        from engine.verses import long_owner_window
        item = catalog_sync.record("24:31")
        self.assertEqual(long_owner_window("24:31", 70), {
            "read_id": 92, "clip_start_ms": 523559, "end_ms": 624900,
            "recording_sha256": "aa3b7e4192581c92bd811bb5a5ed04fb5d5e64985828a532cb7b5a0e63b4271a"})
        for change in ({"start": 523560}, {"end": 624899}):
            with patch("engine.catalog_sync.record", return_value=dict(item, source=dict(item["source"], **change))):
                self.assertIsNone(long_owner_window("24:31", 70))

    def test_nur_window_matches_dispatch_and_three_verified_clips(self):
        from pathlib import Path
        from engine.background_pool import verified_montage
        from engine.renderer import (RenderAyah, RenderBackground, RenderRequest,
                                     build_ffmpeg_command, calculate_background_segments)
        from engine.verses import long_owner_window
        from tests.test_runtime_retry import make_dummy_record

        window = long_owner_window("24:31", 70)
        start, end = window["clip_start_ms"], window["end_ms"]
        seconds = (end - start) / 1000
        sql = Path(__file__).resolve().parents[1] / "supabase/migrations/20261229103000_owner_slot_holds.sql"
        self.assertIn(f"('24:31', {start}, {end}, '{window['recording_sha256']}')", sql.read_text())
        config = RenderConfig(word_sync_catalog=True)
        clips = [make_dummy_record("pexels", str(i), sha=f"{i:064x}", duration=35) for i in range(1, 4)]
        options = dict(target_seconds=seconds, crossfade_seconds=config.crossfade_seconds, max_clips=3)
        self.assertFalse(verified_montage(clips[:2], **options))
        self.assertFalse(verified_montage([replace(c, duration_seconds=34) for c in clips], **options))
        group = verified_montage(clips, **options)
        self.assertEqual(len(group), 3)
        backgrounds = tuple(RenderBackground(str(i), c.duration_seconds, i) for i, c in enumerate(group))
        ayah = RenderAyah(24, 31, "ب", "fixture", "", start, end)
        request = RenderRequest(24, "النور", "An-Nur", (ayah,), "", backgrounds, "")
        plan = calculate_background_segments(request, config)
        cmd = build_ffmpeg_command(request, plan, "test.ass", "fonts", "test.mp4", config, "ffmpeg")
        self.assertEqual(cmd[cmd.index("-t") + 1], "101.3410")
        filters = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("atrim=start=523.5590:end=624.9000,asetpts=PTS-STARTPTS", filters)
        self.assertNotIn("atempo", filters)
        self.assertTrue(all(c.playback_speed == 1 for c in plan))
        self.assertAlmostEqual(sum(c.segment_duration_seconds for c in plan) - 2*config.crossfade_seconds,
                               101.341)

    def test_requires_both_flags_and_owner_mode(self):
        request = RunRequest(owner_ayah_key="22:5", owner_cycle_number=1,
                             render_config=RenderConfig(word_sync_catalog=True))
        self.assertFalse(request.long_catalog_ayah_enabled)
        self.assertFalse(replace(request, render_config=RenderConfig(),
                                 allow_long_owner_ayah=True).long_catalog_ayah_enabled)
        self.assertFalse(replace(request, owner_ayah_key=None, owner_cycle_number=None,
                                 allow_long_owner_ayah=True).long_catalog_ayah_enabled)
