"""Meaning-aware, lossless note cards for the bilingual renderer."""
import unittest

from engine.renderer import paginate_footnote_text as pages


class NotePaginationTests(unittest.TestCase):
    def test_separate_numbered_notes_before_filling_a_card(self):
        a = "[7] These are distinct examples."
        b = "[8] This next note explains a different expression."
        self.assertEqual(pages(a + "\n " + b, 60), [a, b])

    def test_keep_negation_in_the_same_clause(self):
        a = "[147] A seat. It is not to be confused with the throne,"
        b = "which has a different meaning."
        result = pages(a + " " + b, 58)
        self.assertEqual(result, [a, b])

    def test_german_clause_and_sentence(self):
        a = "[2] Sie wussten nicht, was geschah."
        b = "Und niemand konnte sie warnen."
        self.assertEqual(pages(a + " " + b, 51), [a, b])
        self.assertEqual(pages("Die Aussage gilt nicht für alle, sondern nur für diese Gruppe.", 36),
                         ["Die Aussage gilt nicht für alle,", "sondern nur für diese Gruppe."])

    def test_do_not_split_marker_or_lose_unicode(self):
        text = "[8] First. [9] Ein Wort – das Beispiel. [10] Last."
        result = pages(text, 18)
        self.assertEqual(" ".join(result), text)
        self.assertFalse(any(page.endswith("]") for page in result))
        self.assertTrue(all(len(page) <= 18 for page in result))
        self.assertEqual(pages("x" * 110), ["x" * 110])

    def test_reviewed_breaks_require_exact_tokens_and_default_capacity(self):
        import hashlib
        from unittest.mock import patch
        from engine.note_breaks import NOTE_BREAKS

        self.assertEqual(len(NOTE_BREAKS), 39)
        for digest, cuts in NOTE_BREAKS.items():
            self.assertRegex(digest, r"^[a-f0-9]{64}$")
            self.assertEqual(cuts, sorted(set(cuts)))
            self.assertGreater(min(cuts), 0)
        words = ["example"] * 15
        text = " ".join(words)
        key = hashlib.sha256(text.encode()).hexdigest()
        with patch.dict(NOTE_BREAKS, {key: [4, 9]}):
            self.assertEqual([len(x.split()) for x in pages(text)], [4, 5, 6])
            self.assertEqual(pages(text), pages("\n".join(words)))
            self.assertEqual(len(pages(text + ".")), 2)
            self.assertTrue(all(len(x) <= 35 for x in pages(text, 35)))
