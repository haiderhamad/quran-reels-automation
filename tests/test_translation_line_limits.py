"""Per-language line limits apply to the same measured plans used for final ASS."""
import json
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from engine.job import build_render_config_from_stored_config
from engine.renderer import (
    RenderAyah, RenderConfig, RenderRequest, RenderTranslation, SubtitlePreflightError,
    _select_measured_phrase_plan, build_ass_text_probe, generate_ass_subtitles, measure_ass_text_block,
    preflight_subtitle_layout, resolve_ffmpeg_binary,
)
from engine.storage import StoredConfig, stored_config_from_dict
from engine.subtitles import SubtitleConfig, TextBlockBounds


class TranslationLineLimitTests(unittest.TestCase):
    def measure_panel(self, counts, saved_limit=3, height=40):
        config = build_render_config_from_stored_config({"translation_max_lines": saved_limit})
        ayah = RenderAyah(2, 1, "arabic", "", "", 0, 4000,
                          tuple(RenderTranslation(lang, lang) for lang in counts))

        def measure(text, *, font_size, **kwargs):
            if text in counts:
                self.assertEqual(font_size, config.subtitle_config.translation_font_size)
            return TextBlockBounds(-50, 0, 50, height, counts.get(text, 1))

        with patch("engine.renderer.measure_ass_text_block", side_effect=measure):
            _, panels = _select_measured_phrase_plan(ayah, config, fonts_dir="", ffmpeg_bin="ffmpeg")
        return panels

    def test_four_lines_fit_in_each_language_at_the_legacy_default(self):
        for counts in ({"en": 4}, {"de": 4}, {"en": 4, "de": 4}):
            with self.subTest(counts=counts):
                panels = self.measure_panel(counts)
                self.assertEqual(len(panels), 1)
                self.assertEqual([b.line_count for b in panels[0].translation_bounds], list(counts.values()))

    def test_fifth_line_fits_in_either_translation_at_the_configured_font_size(self):
        for counts in ({"en": 5}, {"de": 5}, {"en": 5, "de": 5}):
            with self.subTest(counts=counts):
                panel, = self.measure_panel(counts)
                self.assertEqual([b.line_count for b in panel.translation_bounds], list(counts.values()))

    def test_errors_report_the_offending_language_and_its_effective_limit(self):
        for counts, setting, language, limit in (
            ({"en": 2, "de": 4}, 1, "en", 1), ({"en": 3, "de": 4}, 2, "en", 2),
        ):
            with self.subTest(counts=counts, setting=setting):
                with self.assertRaises(SubtitlePreflightError) as ctx:
                    self.measure_panel(counts, setting)
                self.assertEqual((ctx.exception.language, ctx.exception.allowed_lines, ctx.exception.required_lines),
                                 (language, limit, counts[language]))

    def native_full_ayah(self, repeat):
        german = ("Ein öffentlicher Testabsatz für den mehrsprachigen Untertitel. " * repeat).strip()
        english = "An English example for a complete subtitle."
        ayah = RenderAyah(
            2, 1, "نَصٌّ عَرَبِيٌّ لِلتَّجْرِبَةِ", "", "", 1000, 9000,
            (RenderTranslation("en", english, "Example note.", "", ""),
             RenderTranslation("de", german)),
        )
        request = RenderRequest(2, "البقرة", "Al-Baqarah", (ayah,), "", (), "")
        config = RenderConfig(
            fonts_dir=str(Path(__file__).resolve().parents[1] / "assets" / "fonts"),
            subtitle_config=SubtitleConfig(
                arabic_font_size=160, translation_font_size=30, translation_max_lines=4,
                arabic_translation_gap_px=120, translation_stack_gap_px=120,
            ),
        )
        return request, config, german, english

    def test_native_full_ayah_fits_more_than_five_lines_at_the_selected_size(self):
        request, config, german, english = self.native_full_ayah(8)
        result = preflight_subtitle_layout(request, config)
        panel, = result.panels
        self.assertEqual(dict(panel.translation_lines)["de"], 6)
        self.assertEqual(panel.visible_translation_stack_gaps, (120,))
        self.assertEqual(panel.translation_font_size, 30)
        self.assertLess(panel.group_visible_range[1], 1630)
        ass = generate_ass_subtitles(request, config)
        self.assertIn(german, ass)
        self.assertIn(english, ass)
        self.assertIn("Example note.", ass)
        self.assertIn("0:00:00.00,0:00:08.00,QuranPhraseTr", ass)

    def test_native_tall_stack_moves_up_to_clear_the_footnote(self):
        request, config, _, _ = self.native_full_ayah(37)
        with_note, = preflight_subtitle_layout(request, config).panels
        without_note, = preflight_subtitle_layout(request, replace(config, render_footnotes=False)).panels
        self.assertGreater(without_note.group_visible_range[1], 1680)
        self.assertLess(with_note.group_visible_range[1], 1660)
        self.assertEqual(with_note.translation_lines, without_note.translation_lines)
        self.assertEqual(with_note.arabic_font_size, without_note.arabic_font_size)

    def test_subtitle_lead_clears_the_previous_ayahs_visible_footnote(self):
        short_request, _, _, _ = self.native_full_ayah(1)
        tall_request, config, _, _ = self.native_full_ayah(37)
        first = short_request.ayahs[0]
        second = replace(
            tall_request.ayahs[0], ayah_number=2, start_ms=9000, end_ms=17000,
            translations=(replace(tall_request.ayahs[0].translations[0], footnotes=""),
                          tall_request.ayahs[0].translations[1]),
        )
        request = replace(tall_request, ayahs=(first, second))
        _, without_lead = preflight_subtitle_layout(request, config).panels
        lead_config = replace(config, subtitle_config=replace(config.subtitle_config, subtitle_lead_ms=750))
        _, with_lead = preflight_subtitle_layout(request, lead_config).panels
        self.assertGreater(without_lead.group_visible_range[1], 1680)
        self.assertLess(with_lead.group_visible_range[1], 1660)

    def test_a_seventh_line_fits_when_measured_height_permits_it(self):
        for counts in ({"en": 7}, {"de": 7}, {"en": 7, "de": 7}):
            with self.subTest(counts=counts):
                panel, = self.measure_panel(counts)
                self.assertEqual([b.line_count for b in panel.translation_bounds], list(counts.values()))

    def test_automatic_overflow_still_rejects_an_oversized_stack(self):
        with self.assertRaisesRegex(SubtitlePreflightError, "exceed the fixed text Safe Zone"):
            self.measure_panel({"en": 6, "de": 6}, height=800)

    def test_native_probe_does_not_accept_a_translation_clipped_between_rows(self):
        request, config, _, _ = self.native_full_ayah(1)
        config = replace(config, subtitle_config=replace(
            config.subtitle_config, subtitle_mode="static_full_ayah",
            header_style="hidden", arabic_font_size=72, arabic_translation_gap_px=80,
        ))
        for word_count, reason in ((390, "fixed text Safe Zone"), (599, "fit inside the measurement frame")):
            with self.subTest(word_count=word_count), self.assertRaisesRegex(SubtitlePreflightError, reason):
                ayah = replace(request.ayahs[0], arabic_text="س", translations=(
                    RenderTranslation("de", " ".join(["xxxxxxxxxxx"] * word_count)),
                ))
                preflight_subtitle_layout(replace(request, ayahs=(ayah,)), config)

    def test_strict_limit_counts_adjacent_native_lines_with_accents(self):
        request, config, _, _ = self.native_full_ayah(1)
        ayah = replace(request.ayahs[0], translations=(RenderTranslation("en", "Épigraph gyp\nÉpigraph gyp"),))
        config = replace(config, subtitle_config=replace(config.subtitle_config, translation_max_lines=1))
        with self.assertRaises(SubtitlePreflightError) as caught:
            preflight_subtitle_layout(replace(request, ayahs=(ayah,)), config)
        self.assertEqual((caught.exception.allowed_lines, caught.exception.required_lines), (1, 2))

    def test_completion_probe_preserves_native_wrap_for_the_dashboard_sample(self):
        root = Path(__file__).resolve().parents[1]
        samples = json.loads((root / "apps/dashboard/scripts/assets/preview-samples.json").read_text())
        text = next(sample["de"] for sample in samples if sample["verse"] == "2:169")
        ffmpeg = resolve_ffmpeg_binary()
        style = dict(font_name="Noto Sans", font_size=50, video_width=1080, video_height=1920,
                     margin_sides=80, fonts_dir=str(root / "assets/fonts"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "sample.ass").write_text(build_ass_text_probe(text, **style))
            subprocess.run(
                [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=1:d=1,format=rgb24",
                 "-vf", f"ass=sample.ass:fontsdir={style['fonts_dir']}", "-frames:v", "1", "sample.png"],
                cwd=path, check=True, capture_output=True,
            )
            with Image.open(path / "sample.png") as frame:
                left, top, right, bottom = frame.convert("L").point(lambda value: 255 if value > 16 else 0).getbbox()
        bounds = measure_ass_text_block(text, **style, ffmpeg_bin=ffmpeg)
        self.assertEqual((bounds.left_offset, bounds.top_offset, bounds.right_offset, bounds.bottom_offset),
                         (left - 540, top - 320, right - 540, bottom - 320))

    def test_arabic_shrinks_to_fit_the_combined_safe_zone_even_with_two_lines(self):
        config = build_render_config_from_stored_config({"arabic_font_size": 160, "translation_max_lines": 4})
        translations = (RenderTranslation("en", "en"), RenderTranslation("de", "de"))
        ayah = RenderAyah(2, 1, "arabic", "", "", 0, 4000, translations)

        def measure(text, *, font_size, **kwargs):
            if text == "arabic":
                return TextBlockBounds(-50, 0, 50, font_size * 4, 2)
            return TextBlockBounds(-50, 0, 50, 470, 4)

        with patch("engine.renderer.measure_ass_text_block", side_effect=measure):
            _, (panel,) = _select_measured_phrase_plan(ayah, config, fonts_dir="", ffmpeg_bin="ffmpeg")
        self.assertEqual(panel.arabic_font_size, 152)
        self.assertEqual(panel.arabic_bounds.line_count, 2)
        self.assertEqual([bounds.line_count for bounds in panel.translation_bounds], [4, 4])
        self.assertLessEqual(panel.layout.group_bottom_y, 1800)

    def test_safe_area_remains_enforced_at_allowed_line_counts(self):
        with self.assertRaisesRegex(SubtitlePreflightError, "exceed the fixed text Safe Zone"):
            self.measure_panel({"en": 5, "de": 5}, height=800)

    def test_missing_configuration_defaults_english_to_four(self):
        self.assertEqual(SubtitleConfig().translation_max_lines, 4)
        for saved in ({}, StoredConfig(), stored_config_from_dict({})):
            self.assertEqual(build_render_config_from_stored_config(saved).subtitle_config.translation_max_lines, 4)
