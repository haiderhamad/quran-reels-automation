"""Offline scheduled rehearsal. No live credentials, recordings or social posts."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from engine import catalog_sync
from engine.audio import AyahTiming, SurahAudio, build_surah_audio_url
from engine.calm_reels_cycle import FreshCycleSnapshot, owner_ordered_keys
from engine.job import JobRequest, run_job
from engine.main import DownloadedBackground, generate_reel
from engine.renderer import resolve_ffmpeg_binary
from engine.scheduler import scheduler_tick
from engine.storage import PublishingScheduleEntry, StoredConfig
from engine.translation import TranslationAyah, TranslationSurah
from tests.runtime_fixtures import make_mock_candidate, make_mock_quran_data, make_mock_translation_data
from tests.test_runtime_retry import make_dummy_record

ROOT = Path(__file__).resolve().parents[1]
KEY = "2:43"  # 11 seconds, above the 10-second scheduled minimum.


def datasets():
    samples = json.loads((ROOT / "apps/dashboard/scripts/assets/preview-samples.json").read_bytes())
    item = next(row for row in samples if row["verse"] == KEY)
    quran = make_mock_quran_data()
    surah = quran.get_surah(2)
    words = list(surah.ayahs)
    words[42] = replace(words[42], arabic_text=item["arabic"])
    quran = replace(quran, surahs=(quran.surahs[0], replace(surah, ayahs=tuple(words)), *quran.surahs[2:]))
    translations = {}
    base = make_mock_translation_data()
    for lang, name, version in (("en", "english_rwwad", "1.0.19"), ("de", "german_rwwad", "1.0.15")):
        source = replace(base.source, language_iso_code=lang, translation_key=name, version=version)
        lines = [TranslationAyah(2, n, "Fixture", "") for n in range(1, 43)]
        lines.append(TranslationAyah(2, 43, item[lang], item["footnotes"][lang]))
        translations[lang] = replace(base, source=source, surahs=(
            base.surahs[0], TranslationSurah(2, 43, tuple(lines)), *base.surahs[2:]))
    return quran, translations


class DryCycleTests(unittest.TestCase):
    @patch("socket.socket.connect", side_effect=AssertionError("Network forbidden during rehearsal"))
    def test_scheduled_generation_through_simulated_delivery(self, connect):
        with TemporaryDirectory() as directory:
            self.rehearse(Path(directory))
        connect.assert_not_called()

    def rehearse(self, folder):
        row = catalog_sync.record(KEY)
        start, end = row["source"]["start"], row["source"]["end"]
        timing = SurahAudio(2, build_surah_audio_url(2), (AyahTiming(2, 43, start, end),))
        audio, bg, output = folder / "silent.mp3", folder / "plain.mp4", folder / "render.mp4"
        cmd = [resolve_ffmpeg_binary(), "-v", "error", "-f", "lavfi", "-i"]
        subprocess.run(cmd + [f"anullsrc=r=16000:cl=mono:d={end/1000+1}", "-b:a", "16k", str(audio)], check=True)
        subprocess.run(cmd + ["color=0x20332e:s=1080x1920:r=30:d=15", "-c:v", "libx264",
                              "-preset", "ultrafast", "-threads", "2", str(bg)], check=True)
        # Bind only the test clock to silence. Production digest checks remain active.
        fixture = dict(row, audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest())
        sha = hashlib.sha256(bg.read_bytes()).hexdigest()
        pool = MagicMock()
        pool.stale_record_ids.return_value = frozenset()
        pool.list_usage.return_value = ()
        pool.list_verified.return_value = (make_dummy_record("pexels", "101", variant_id="1010", sha=sha, duration=15),)
        provider = MagicMock()
        provider.name = "pexels"
        provider.resolve_variant.return_value = make_mock_candidate(101, 15)
        quran, translations = datasets()
        results = []

        def generate(request, **callbacks):
            cfg = replace(request.render_config, fonts_dir=str(ROOT / "assets/fonts"))
            result = generate_reel(
                replace(request, output_path=str(output), render_config=cfg, max_render_attempts=1),
                quran_data=quran, translation_data_by_language=translations,
                fetch_timing_soar_fn=lambda: (2,), fetch_surah_timing_fn=lambda *a, **kw: timing,
                download_audio_fn=lambda *a, **kw: str(audio), background_pool_provider=provider,
                search_backgrounds_fn=lambda *a, **kw: (),
                download_background_fn=lambda c, **kw: DownloadedBackground(
                    candidate=c, local_path=str(bg), content_sha256=sha, file_size_bytes=bg.stat().st_size),
                **callbacks,
            )
            results.append(result)
            return result

        store = MagicMock()
        store.load_config.return_value = StoredConfig(
            automation_enabled=True, reciter_reuse_confirmed=True, translation_languages=("en", "de"),
            min_duration_seconds=10, publishing_schedule=(PublishingScheduleEntry(id="morning", time="09:00"),))
        keys = owner_ordered_keys()
        store.load_calm_reels_v1_fresh_cycle.return_value = FreshCycleSnapshot(
            1, "2026-10-28T21:16:47Z", frozenset(keys[:keys.index(KEY)]))
        store.load_calm_reels_v1_reviewed_passage_approvals.return_value = ()
        store.get_run_record.return_value = store.pending_owner_dispatch_run.return_value = None
        now = datetime(2026, 12, 31, 8, 5, tzinfo=timezone.utc)
        claims = set()
        queue = []

        def claim(day, slot):
            if (day, slot) in claims:
                return False
            claims.add((day, slot))
            return True

        for expected in [("morning",), ()]:
            tick = scheduler_tick(store.load_config.return_value, now=now,
                                  run_exists=lambda *_: False, claim_slot=claim,
                                  dispatch_slot=lambda day, slot: queue.append((day, slot)))
            self.assertEqual(tick.dispatched_slot_ids, expected)
        self.assertEqual(queue, [("2026-12-31", "morning")])
        day, slot = queue[0]
        run_id = f"scheduled_{day.replace('-', '')}_{slot}"
        store.get_scheduler_claim.return_value = {
            "berlin_date": "2026-12-31", "slot_id": "morning", "run_id": run_id,
            "status": "DISPATCHED", "value": {"claimed_at": "2026-12-31T08:00:00Z"}}
        env = dict.fromkeys(("GITHUB_ACTIONS", "QURAN_REELS_V1_PUBLISH_ENABLED", "RECITER_REUSE_CONFIRMED",
                             "BUFFER_PUBLISHING_ENABLED", "BUFFER_FACEBOOK_ENABLED", "BUFFER_INSTAGRAM_ENABLED",
                             "QURAN_REELS_WORD_SYNC"), "true")
        env.update(STATE_AUTHORITY="supabase", QURAN_REELS_V1_MODE="publish", PUBLISHER_BACKEND="buffer")
        with (patch("engine.job.get_active_state_store", return_value=store),
              patch("engine.job.get_background_pool_repository", return_value=pool),
              patch("engine.job.generate_reel", side_effect=generate),
              patch("engine.catalog_sync.record", side_effect={KEY: fixture}.__getitem__),
              patch("engine.job.upload_reel", return_value="media/demo.mp4") as upload,
              patch("engine.job.ensure_public_media_delivery", side_effect=lambda r, _: (r, "https://example.test")),
              patch("engine.job.load_buffer_config_from_env"),
              patch("engine.job.BufferClient") as buffer,
              patch("engine.facebook_delivery_verification.confirm_after_buffer_acceptance",
                    side_effect=lambda r, **_: (r, "Delivery pending")) as receipt):
            send = buffer.return_value.submit_owner_v1_pair
            send.side_effect = lambda r, **_: replace(r, facebook_status="ACCEPTED", instagram_status="ACCEPTED")
            job = run_job(JobRequest(slot=slot, requested_run_id=run_id, seed=43), env=env,
                          client=MagicMock(), b2_config=MagicMock(),
                          now=now)
        self.assertEqual(job.status, "SUCCESS", job.failure_reason)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].provenance["subtitle_ayahs"][0]["subtitle_mode"], "CATALOG_WORD_SYNC")
        self.assertEqual(results[0].provenance["subtitle_ayahs"][0]["translation_scope"], "phrase")
        self.assertEqual(results[0].provenance["owner_v1"]["ayah_key"], KEY)
        self.assertAlmostEqual(results[0].duration_seconds, 11, delta=.15)
        self.assertTrue(results[0].final_safety_result.safe)
        self.assertGreater(results[0].final_safety_result.frames_scanned, 0)
        store.start_run_record.assert_called_once()
        self.assertEqual(store.start_run_record.call_args.args[0].run_id, run_id)
        store.complete_run_record.assert_called_once()
        saved = store.complete_run_record.call_args.args[0]
        self.assertTrue(saved.final_safety_passed)
        self.assertEqual(saved.media_key, "media/demo.mp4")
        self.assertEqual((job.facebook_status, job.instagram_status), ("ACCEPTED", "ACCEPTED"))
        receipt.assert_called_once()
        self.assertEqual(receipt.call_args.args[0].run_id, run_id)
        self.assertEqual(job.publishing_warning, "Delivery pending")
        store.record_calm_reels_v1_verified_facebook_post.assert_not_called()
        upload.assert_called_once()
        send.assert_called_once()
