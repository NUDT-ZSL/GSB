import unittest

from signmath.config import DEFAULT_RULES
from signmath.subtitles import enumerate_candidates


class CandidateEnumerationTest(unittest.TestCase):
    def test_covers_every_slot_and_font(self):
        candidates = enumerate_candidates("加法", DEFAULT_RULES)
        expected = len(DEFAULT_RULES.slots) * len(DEFAULT_RULES.font_tiers)
        self.assertEqual(len(candidates), expected)

        slot_names = {slot.name for slot in DEFAULT_RULES.slots}
        font_names = {font.name for font in DEFAULT_RULES.font_tiers}
        seen_slots = {candidate.slot_name for candidate in candidates}
        seen_fonts = {candidate.font_name for candidate in candidates}
        self.assertEqual(seen_slots, slot_names)
        self.assertEqual(seen_fonts, font_names)

    def test_candidate_ids_unique(self):
        candidates = enumerate_candidates("减法", DEFAULT_RULES)
        ids = [candidate.candidate_id for candidate in candidates]
        self.assertEqual(len(ids), len(set(ids)))

    def test_text_width_drives_rect_size(self):
        small = enumerate_candidates("加法", DEFAULT_RULES)
        wide = enumerate_candidates("四则运算", DEFAULT_RULES)
        small_rect = next(
            candidate
            for candidate in small
            if candidate.candidate_id == "底部中|中号"
        )
        wide_rect = next(
            candidate
            for candidate in wide
            if candidate.candidate_id == "底部中|中号"
        )
        self.assertEqual(small_rect.rect.w, 2 * 14)
        self.assertEqual(wide_rect.rect.w, 4 * 14)


if __name__ == "__main__":
    unittest.main()
