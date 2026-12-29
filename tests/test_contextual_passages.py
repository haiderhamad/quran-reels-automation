"""Offline context proposals must never imply publication approval."""
import unittest
from unittest.mock import patch
import json

from engine import owner_reviewed_passages as passages
from engine.calm_reels_cycle import FreshCycleSnapshot, choose_next_owner_ayah, owner_ordered_keys


class ContextualPassageTests(unittest.TestCase):
    def test_candidate_coverage_and_no_editorial_exceptions(self):
        groups = passages.contextual_passage_candidates()
        keys = [key for group in groups for key in group]
        self.assertEqual((69, 302), (len(groups), len(set(keys))))
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(set(keys).isdisjoint({"5:104", "57:18", "40:56", "25:70", "7:30", "22:15"}))

    def test_preview_selects_exact_passage_without_granting_review(self):
        groups = passages.contextual_passage_candidates()
        catalog = owner_ordered_keys()
        before = frozenset(catalog[:catalog.index("94:5")])
        cycle = FreshCycleSnapshot(1, "2026-10-28T21:16:47Z", before)
        choice = choose_next_owner_ayah(cycle, reviewed_passages=groups)
        self.assertEqual(("94:5", "94:6", "94:7", "94:8"), choice.reviewed_ayah_keys)
        self.assertIsNone(choice.reviewed_approval)
        self.assertFalse(choose_next_owner_ayah(cycle).reviewed_ayah_keys)
        with self.assertRaises(ValueError):
            passages.require_reviewed_owner_passage(choice.reviewed_ayah_keys)

    def test_invalid_or_mislabelled_data_rejects_all_candidates(self):
        row = dict(first="94:5", last="94:8", theme="Ease and devotion", duration_ms=0)
        from engine.catalog_sync import record
        row["duration_ms"] = record("94:8")["source"]["end"] - record("94:5")["source"]["start"]
        passages.contextual_passage_candidates()  # Load source evidence before mocking file reads.
        for rows in ([], [row, row], [dict(row, last="94:6")], [dict(row, first="1:1", last="1:7")],
                     [dict(row, duration_ms=12000)], [dict(row, approved=True)], [dict(row, theme=" ")]):
            with self.subTest(rows=rows), patch("pathlib.Path.read_text", return_value=json.dumps(rows)):
                with self.assertRaises(ValueError):
                    passages.contextual_passage_candidates()
