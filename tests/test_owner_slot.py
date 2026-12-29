"""Offline selection and scheduling regressions. Provider calls are replaced."""
from dataclasses import replace
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from engine.calm_reels_cycle import FreshCycleSnapshot, choose_next_owner_ayah, owner_ordered_keys
from engine.job import JobRequest, run_job
from engine.main import RunResult
from engine.scheduler import scheduler_tick
from engine.storage import PublishingScheduleEntry, StoredConfig
from engine.supabase_state import SupabaseConfig, SupabaseStateStore, SupabaseStateError
from engine.verses import AyahTiming, VerseSelectionError, select_owner_v1_ayah_candidate
from engine.config import DurationConfig, VerseSelectionLimits


class SlotTests(TestCase):
    def test_midnight_preserves_slot_date_in_summer_winter_and_at_year_boundary(self):
        for when, expected in (("2026-07-12T22:40:00Z", "2026-07-12"),
                               ("2026-12-31T23:10:00Z", "2026-12-31"),
                               ("2026-12-31T23:41:00Z", None)):
            config = StoredConfig(automation_enabled=True, publishing_schedule=(
                PublishingScheduleEntry(id="morning", time="23:55"),))
            claims = []
            scheduler_tick(config, now=datetime.fromisoformat(when), run_exists=lambda *_: False,
                           claim_slot=lambda date, slot: claims.append(date) or True,
                           dispatch_slot=lambda *_: None)
            self.assertEqual(claims, [expected] if expected else [])

    def test_held_is_neither_a_receipt_nor_a_pair_member(self):
        snapshot = FreshCycleSnapshot(1, "2026-10-28T12:00:00Z", frozenset({"1:1"}))
        held = choose_next_owner_ayah(replace(snapshot, held_keys=frozenset({"1:4"})), reviewed_passages=())
        self.assertEqual((held.next_ayah_key, held.pending_successor, held.confirmed_count), ("1:3", None, 1))
        all_but_one = replace(snapshot, confirmed_ayahs=frozenset(owner_ordered_keys()) - {"114:6"})
        stalled = choose_next_owner_ayah(replace(all_but_one, held_keys=frozenset({"114:6"})), reviewed_passages=())
        self.assertEqual(stalled.state, "HELD_FOR_REVIEW")
        self.assertEqual(choose_next_owner_ayah(all_but_one, reviewed_passages=()).next_ayah_key, "114:6")

    def test_pair_cannot_take_first_member_of_a_reviewed_unit(self):
        snapshot = FreshCycleSnapshot(1, "2026-10-28T12:00:00Z", frozenset({"1:1"}))
        result = choose_next_owner_ayah(snapshot, reviewed_passages=(("1:4", "1:5", "1:6"),))
        self.assertIsNone(result.pending_successor)

    def test_only_authenticated_duration_errors_supply_measured_evidence(self):
        with patch("engine.calm_reels_cycle.require_owner_ayah_source", return_value="a" * 64):
            for rows, duration in (([AyahTiming(1, 3, 0, 70.001, "a", "b")], 70001),
                                   ([AyahTiming(1, 3, 0, 8, "a", "b")], 8000), ([], None)):
                with self.assertRaises(VerseSelectionError) as error:
                    select_owner_v1_ayah_candidate(rows, "1:3", duration_config=DurationConfig(10, 70),
                                                   limits=VerseSelectionLimits())
                self.assertEqual(getattr(error.exception, "duration_ms", None), duration)

    def test_simultaneous_start_never_upserts_the_winners_record(self):
        store = SupabaseStateStore(SupabaseConfig("https://example.test", "fixture"), session=MagicMock())
        store.session.request.return_value = MagicMock(ok=False, status_code=409)
        from engine.storage import RunRecord
        record = RunRecord(run_id="scheduled_20260101_morning", run_kind="scheduled",
                           slot="morning", schedule_slot_id="morning", date="2026-01-01",
                           status="STARTED", started_at="2026-01-01T08:00:00Z", stage="STAGE_STARTED")
        with self.assertRaises(SupabaseStateError):
            store.start_run_record(record)
        self.assertNotIn("merge-duplicates", store.session.request.call_args.kwargs["headers"]["Prefer"])


class FallbackTests(TestCase):
    def setUp(self):
        self.store = MagicMock()
        self.store.load_config.return_value = StoredConfig(
            automation_enabled=True, reciter_reuse_confirmed=True, facebook_enabled=True, instagram_enabled=True,
            min_duration_seconds=10, max_duration_seconds=70,
            publishing_schedule=(PublishingScheduleEntry(id="morning", time="23:55"),))
        self.store.load_calm_reels_v1_fresh_cycle.return_value = FreshCycleSnapshot(
            1, "2026-10-28T21:16:47Z", frozenset())
        self.store.load_calm_reels_v1_reviewed_passage_approvals.return_value = ()
        self.store.get_run_record.return_value = None
        self.store.get_scheduler_claim.return_value = {
            "berlin_date": "2026-12-31", "slot_id": "morning", "run_id": "scheduled_20261231_morning",
            "status": "DISPATCHED", "value": {"claimed_at": "2026-12-31T23:05:00Z"},
        }
        self.store.pending_owner_dispatch_run.return_value = None
        self.held = set()
        self.store.load_calm_reels_v1_fresh_cycle.side_effect = lambda: replace(
            self.store.load_calm_reels_v1_fresh_cycle.return_value, held_keys=frozenset(self.held))
        self.store.hold_owner_candidate.side_effect = lambda **data: self.held.update(data["keys"])
        self.env = dict.fromkeys(("GITHUB_ACTIONS", "QURAN_REELS_V1_PUBLISH_ENABLED", "RECITER_REUSE_CONFIRMED",
                                  "BUFFER_PUBLISHING_ENABLED", "BUFFER_FACEBOOK_ENABLED", "BUFFER_INSTAGRAM_ENABLED"), "true")
        self.env.update(STATE_AUTHORITY="supabase", QURAN_REELS_V1_MODE="publish", PUBLISHER_BACKEND="buffer")
        self.slot = JobRequest(slot="morning", requested_run_id="scheduled_20261231_morning")
        self.requests = []
        self.failure = RunResult(False, "morning", failure_reason="OWNER_V1_EXACT_DURATION_OUT_OF_RANGE",
                                 provenance={"owner_duration_ms": 70001,
                                             "owner_hold_reason": "OWNER_V1_EXACT_DURATION_OUT_OF_RANGE"})

    def run_slot(self, outcomes):
        def generate(request, **_):
            self.assertEqual(request.render_config.word_sync_catalog, self.env.get("QURAN_REELS_WORD_SYNC") == "true")
            self.requests.append(request.owner_ayah_key)
            return outcomes.pop(0)
        with (patch("engine.job.get_active_state_store", return_value=self.store),
              patch("engine.job.get_background_pool_repository"),
              patch("engine.job.generate_reel", side_effect=generate),
              patch("engine.job.upload_reel", return_value="media/demo.mp4"),
              patch("engine.job.ensure_public_media_delivery", side_effect=lambda r, _: (r, "https://example.test")),
              patch("engine.job.load_buffer_config_from_env"),
              patch("engine.job.BufferClient") as buffer,
              patch("engine.facebook_delivery_verification.confirm_after_buffer_acceptance",
                    side_effect=lambda r, **_: (r, "Delivery pending"))):
            self.send = buffer.return_value.submit_owner_v1_pair
            self.send.side_effect = lambda r, **_: replace(r, facebook_status="ACCEPTED", instagram_status="ACCEPTED")
            return run_job(self.slot, env=self.env, client=MagicMock(), b2_config=MagicMock(),
                           now=datetime(2026, 12, 31, 23, 10, tzinfo=timezone.utc))

    def test_one_slot_one_send_after_candidate_duration_failure(self):
        second = RunResult(True, "morning", surah_number=1, first_ayah=3, last_ayah=3, duration_seconds=12,
                           output_path="/tmp/fixture.mp4", provenance={"owner_v1": {
                               "ayah_key": "1:3", "cycle_number": 1, "editorial_selection_only": True}})
        result = self.run_slot([self.failure, second])
        self.assertEqual((result.status, result.date), ("SUCCESS", "2026-12-31"), result.failure_reason)
        self.assertEqual(self.requests, ["1:1", "1:3"])
        self.assertEqual(self.held, {"1:1"})
        self.store.start_run_record.assert_called_once()
        self.send.assert_called_once()

    def test_32_holds_bound_the_slot(self):
        self.assertEqual(self.run_slot([self.failure] * 33).status, "FAILED")
        self.assertEqual(self.requests, list(owner_ordered_keys()[:32]))
        self.assertEqual(self.held, set(self.requests))
        self.send.assert_not_called()

    def test_18_holds_one_slot_one_send(self):
        key = owner_ordered_keys()[18]
        surah, ayah = map(int, key.split(":"))
        success = RunResult(True, "morning", surah_number=surah, first_ayah=ayah, last_ayah=ayah,
                            duration_seconds=12, output_path="/tmp/fixture.mp4", provenance={"owner_v1": {
                                "ayah_key": key, "cycle_number": 1, "editorial_selection_only": True}})
        self.assertEqual(self.run_slot([self.failure] * 18 + [success]).status, "SUCCESS")
        self.assertEqual([c.kwargs["attempt"] for c in self.store.hold_owner_candidate.call_args_list],
                         list(range(1, 19)))
        self.store.start_run_record.assert_called_once()
        self.send.assert_called_once()

    def test_stale_cycle_cannot_revisit_an_earlier_hold(self):
        def stale(**data):
            self.held = set(data["keys"])
        self.store.hold_owner_candidate.side_effect = stale
        self.run_slot([self.failure] * 4)
        self.assertEqual(self.requests, ["1:1", "1:3"])
        self.send.assert_not_called()

    def test_editorial_and_coverage_evidence(self):
        from engine.owner_eligibility import editorial_issue
        for key in ("5:104", "57:18", "40:56", "25:70", "7:30", "22:15"):
            self.assertEqual(editorial_issue(("1:3", key)),
                             {"verse_key": key, "issue": "context" if key == "22:15" else "source"})
        self.assertIsNone(editorial_issue(("1:3",)))
        reason = "OWNER_V1_BACKGROUND_COVERAGE"
        refusal = RunResult(False, "morning", surah_number=1, first_ayah=1, last_ayah=1,
                            failure_reason=reason, provenance={"owner_hold_reason": reason,
                            "owner_duration_ms": 24000, "owner_layout": {"verse_key": "1:1", "issue": "coverage"}})
        self.run_slot([refusal, replace(self.failure, provenance={})])
        self.assertEqual(self.requests, ["1:1", "1:3"])
        self.send.assert_not_called()

    def test_no_retry_for_missing_evidence_or_failed_hold(self):
        self.run_slot([replace(self.failure, provenance={})])
        self.assertEqual(self.requests, ["1:1"])
        self.store.hold_owner_candidate.assert_not_called()
        self.store.hold_owner_candidate.side_effect = TimeoutError()
        self.run_slot([self.failure])
        self.assertEqual(self.requests, ["1:1", "1:1"])
        self.send.assert_not_called()

    def test_word_timing_hold_uses_one_alternate_before_dispatch(self):
        self.env["QURAN_REELS_WORD_SYNC"] = "true"
        from engine.catalog_sync import TIMING_HASH
        self.store.load_calm_reels_v1_fresh_cycle.return_value = FreshCycleSnapshot(
            1, "2026-10-28T21:16:47Z", frozenset({"1:1"}))
        refused = RunResult(False, "morning", surah_number=1, first_ayah=3, last_ayah=4,
            failure_reason="Timing refused", provenance={
                "owner_layout": {"verse_key": "1:4", "issue": "window", "bundle": TIMING_HASH},
                "owner_hold_reason": "OWNER_V1_WORD_TIMING_REFUSED", "owner_duration_ms": 12880})
        self.run_slot([refused, RunResult(False, "morning", failure_reason="technical")])
        self.assertEqual(self.requests, ["1:3", "1:5"])
        self.assertEqual(self.held, {"1:3", "1:4"})
        self.send.assert_not_called()

    def test_exact_native_line_overflow_holds_the_entire_selected_pair(self):
        from engine.renderer import SubtitlePreflightError
        from engine.main import _measured_owner_overflow
        self.store.load_calm_reels_v1_fresh_cycle.return_value = FreshCycleSnapshot(
            1, "2026-10-28T21:16:47Z", frozenset({"1:1"}))
        error = SubtitlePreflightError(verse_key="1:4", reason="measured", translation_stack_gap_px=None,
            attempted_boundaries=("plan",), language="en", allowed_lines=2, required_lines=3, panel_index=0)
        evidence = _measured_owner_overflow(error, ("1:3", "1:4"), ("en",))
        self.assertEqual(evidence["required_lines"], 3)
        refused = RunResult(False, "morning", surah_number=1, first_ayah=3, last_ayah=4,
                            failure_reason=str(error), provenance={"owner_layout": evidence,
                                "owner_hold_reason": "OWNER_V1_MEASURED_LAYOUT_OVERFLOW", "owner_duration_ms": 12880})
        self.run_slot([refused, RunResult(False, "morning", failure_reason="technical")])
        self.assertEqual(self.requests, ["1:3", "1:5"])
        self.assertEqual(self.held, {"1:3", "1:4"})
        self.send.assert_not_called()
        self.assertIsNone(_measured_owner_overflow(error, ("1:3",), ("en",)))
        self.assertIsNone(_measured_owner_overflow(error, ("1:4",), ("de",)))
        technical = SubtitlePreflightError(verse_key="1:4", reason="probe failed",
            translation_stack_gap_px=None, attempted_boundaries=("plan",))
        self.assertIsNone(_measured_owner_overflow(technical, ("1:4",), ("en",)))

    def test_reviewed_unit_holds_only_as_a_whole_with_review_identity(self):
        from engine.owner_reviewed_passages import ReviewedPassageApproval
        review = ReviewedPassageApproval("1:3", "1:7", "private-owner-fixture", "2020-01-01")
        self.store.load_calm_reels_v1_reviewed_passage_approvals.return_value = (review,)
        self.store.load_calm_reels_v1_fresh_cycle.return_value = FreshCycleSnapshot(
            1, "2026-10-28T21:16:47Z", frozenset({"1:1"}))
        self.run_slot([self.failure, RunResult(False, "morning", failure_reason="technical")])
        self.assertEqual(self.held, set(review.ayah_keys))
        self.assertEqual(self.store.hold_owner_candidate.call_args.kwargs["review_sha256"], review.sha256)
        self.send.assert_not_called()

    def test_lost_hold_response_stops_until_reconciled(self):
        store = SupabaseStateStore(SupabaseConfig("https://example.test", "fixture"), session=MagicMock())
        with patch.object(store, "_rpc", return_value={"state":"HELD"}), self.assertRaises(SupabaseStateError):
            store.hold_owner_candidate(run_id="fixture", cycle_number=1, attempt=1, keys=("1:1",),
                reason="OWNER_V1_EXACT_DURATION_OUT_OF_RANGE", duration_ms=70001, review_sha256=None, layout=None)

    def test_worker_refuses_to_start_without_matching_scheduler_reservation(self):
        for claim in (None, {"run_id": "wrong"}, {**self.store.get_scheduler_claim.return_value,
                                                   "value": {"claimed_at":"2026-12-30T23:05:00Z"}}):
            self.store.get_scheduler_claim.return_value = claim
            self.assertEqual(self.run_slot([self.failure]).status, "FAILED")
        self.store.start_run_record.assert_not_called()
        self.assertEqual(self.requests, [])


class UnattendedRehearsal(TestCase):
    def test_two_slots_replay_and_unknown_receipt_do_not_resend(self):
        config = StoredConfig(automation_enabled=True, publishing_schedule=(
            PublishingScheduleEntry(id="morning", time="09:00"),
            PublishingScheduleEntry(id="slot-third", time="20:00"),
        ))
        claims, attempts, receipts = set(), [], {}

        def claim(date, slot):
            if (date, slot) in claims:
                return False
            claims.add((date, slot))
            return True

        def dispatch(date, slot):
            attempts.append((date, slot))
            if slot == "morning":
                raise TimeoutError("Lost delivery acknowledgement")
            receipts[(date, slot)] = "confirmed"

        ticks = [scheduler_tick(config, now=datetime(2026, 12, 29, hour, minute, tzinfo=timezone.utc),
                                run_exists=lambda d, s: (d, s) in receipts, claim_slot=claim,
                                dispatch_slot=dispatch)
                 for hour, minute in ((8, 0), (8, 10), (19, 0), (19, 10))]
        self.assertEqual(ticks[0].failed_slot_ids, ("morning",))
        self.assertEqual(ticks[1].skipped_slot_ids, ("morning",))
        self.assertEqual(ticks[2].dispatched_slot_ids, ("slot-third",))
        self.assertEqual(ticks[3].skipped_slot_ids, ("slot-third",))
        self.assertEqual(attempts, [("2026-12-29", "morning"), ("2026-12-29", "slot-third")])
