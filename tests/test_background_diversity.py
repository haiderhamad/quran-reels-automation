"""Network-free checks of the scheduled search, qualification and rotation paths."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from engine.background_candidates import discover_candidates, qualify_one_claimed_candidate
from engine.background_pool import BackgroundUsageEvent, select_verified_pool_records
from engine.backgrounds import BackgroundDiscoveryPage, DownloadedBackground
from engine.safety import SafetyScanResult
from tests.test_background_candidates import FakePoolRepo, InMemCandidateStore, make_candidate
from tests.test_engine_background_pool import verified


class BackgroundDiversityTests(unittest.TestCase):
    def test_insufficient_length_is_distinct_from_an_empty_pool(self):
        from engine.owner_eligibility import insufficient_coverage
        request = Mock(background_clip_strategy="auto_prefer_single", max_background_clips=3,
                       verified_background_records=())
        from engine.main import RenderConfig
        request.render_config = RenderConfig()
        self.assertFalse(insufficient_coverage(request, 70))
        from engine.background_pool import compute_render_config_fingerprint
        risk = {"fixture_config_fingerprint": compute_render_config_fingerprint(request.render_config),
                "failed_evaluation_rate": 0.914}
        request.verified_background_records = (replace(verified(duration=20), render_robustness=risk),)
        self.assertFalse(insufficient_coverage(request, 70))
        request.verified_background_records = (verified(duration=20),)
        self.assertTrue(insufficient_coverage(request, 70))
        self.assertFalse(insufficient_coverage(request, 40))

    def test_long_inventory_shortfall_prioritizes_other_provider_within_budget(self):
        def provider(name, seconds):
            item = replace(make_candidate(provider=name), duration_seconds=seconds)
            return Mock(search=Mock(return_value=BackgroundDiscoveryPage(name, "sea", 1, 1, (item,), ())))

        providers = {"pexels": provider("pexels", 20), "pixabay": provider("pixabay", 36)}
        store = InMemCandidateStore()
        discover_candidates(store=store, providers=providers, max_candidates=1, max_api_requests=2,
                            page_offset=0, preferred_seconds=35, logger=lambda _: None)
        self.assertEqual([row["provider"] for row in store.rows.values()], ["pixabay"])
        for source in providers.values():
            source.search.assert_called_once()

    def test_discovery_to_qualified_visual_signature(self):
        store, repo = InMemCandidateStore(), FakePoolRepo()
        item = make_candidate()
        page = BackgroundDiscoveryPage("pexels", "sea", 1, 1, (item,), ())
        discover_candidates(store=store, providers={"pexels": Mock(search=Mock(return_value=page))},
                            max_api_requests=1, logger=lambda _: None)
        signature = ("abcdef1234567890",) * 3
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.mp4"
            path.write_bytes(b"sample")
            qualify_one_claimed_candidate(
                store=store, pool_repository=repo, worker_id="offline",
                download_fn=Mock(return_value=DownloadedBackground(item, str(path), 6, "a" * 64)),
                scan_fn=Mock(return_value=SafetyScanResult(
                    True, 81, 20, (), (), animal_policy_status="CLEAR", visual_dhash_v1=signature)),
                logger=lambda _: None,
            )
            self.assertFalse(path.exists())
        self.assertEqual(repo.verified[0].operational_state["visual_dhash_v1"], signature)

    def test_new_provider_id_cannot_reset_recency_of_identical_video(self):
        older, latest = verified(1), verified(2)
        alias = replace(latest, provider_asset_id="3")
        events = [BackgroundUsageEvent(f"run-{day}", r.provider, r.provider_asset_id,
                  r.provider_variant_id, r.record_id, f"2026-03-0{day}T00:00:00Z", 15)
                  for day, r in enumerate((older, latest), 1)]
        selected = select_verified_pool_records([latest, alias, older], events, required_duration_seconds=15)
        self.assertEqual(list(selected), [older, alias, latest])
