"""Offline checks for the nine long Read 92 owner singletons."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from engine import catalog_sync
from engine.config import DurationConfig, VerseSelectionLimits
from engine.main import RunRequest
from engine.renderer import RenderConfig
from engine.verses import AyahTiming, VerseSelectionError, select_owner_v1_ayah_candidate


LONG_MS = {
    "2:187": 70240, "2:259": 70880, "4:23": 72240, "5:6": 73720, "10:24": 72740,
    "22:5": 88460, "24:61": 78820, "33:50": 73900, "58:22": 78472,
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

    def test_default_refuses_all_nine(self):
        for key in LONG_MS:
            with self.subTest(key=key), self.assertRaisesRegex(VerseSelectionError, "OUT_OF_RANGE"):
                self.select(key)

    def test_exact_recording_windows_only(self):
        for key, duration in LONG_MS.items():
            with self.subTest(key=key):
                request = RunRequest(owner_ayah_key=key, owner_cycle_number=1,
                                     render_config=RenderConfig(word_sync_catalog=True),
                                     allow_long_owner_ayah=True)
                self.assertTrue(request.long_catalog_ayah_enabled)
                candidate = self.select(key, allow_long_catalog_ayah=True)
                self.assertEqual(len(candidate.records), 1)
                self.assertEqual(round(candidate.duration_seconds * 1000), duration)
                for kwargs in ({"maximum": 60}, {"shift": 1}):
                    with self.assertRaisesRegex(VerseSelectionError, "OUT_OF_RANGE"):
                        self.select(key, allow_long_catalog_ayah=True, **kwargs)
        with self.assertRaisesRegex(VerseSelectionError, "OUT_OF_RANGE"):
            self.select("24:31", allow_long_catalog_ayah=True)

    def test_requires_both_flags_and_owner_mode(self):
        request = RunRequest(owner_ayah_key="22:5", owner_cycle_number=1,
                             render_config=RenderConfig(word_sync_catalog=True))
        self.assertFalse(request.long_catalog_ayah_enabled)
        self.assertFalse(replace(request, render_config=RenderConfig(),
                                 allow_long_owner_ayah=True).long_catalog_ayah_enabled)
        self.assertFalse(replace(request, owner_ayah_key=None, owner_cycle_number=None,
                                 allow_long_owner_ayah=True).long_catalog_ayah_enabled)
