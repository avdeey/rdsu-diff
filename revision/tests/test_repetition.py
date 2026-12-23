import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from repetition import edit_regions, git_lines, near_edit, repeat_score, scores


class RepeatScoreTests(unittest.TestCase):
    def test_overlapping_occurrences_are_insufficient(self):
        old = git_lines("a\na\na\na\na\n")
        self.assertEqual(repeat_score(old, bytearray([1] * 5)), 0)
        old.append("a\n")
        self.assertEqual(repeat_score(old, bytearray([1] * 6)), 1)

    def test_empty_and_whitespace_lines_are_excluded(self):
        for text in ("a\n\nb\n" * 2, "a\n  \nb\n" * 2, "1\n2\na\n" * 2):
            with self.subTest(text=text):
                old = git_lines(text)
                self.assertEqual(repeat_score(old, bytearray([1] * len(old))), 0)
                self.assertEqual(repeat_score(old, bytearray([1] * len(old)), normalized=True), 0)

    def test_indentation_changes_key_and_not_eligibility(self):
        before = "a\nb\nc\n--\n a\n b\n c\n"
        after = before.replace("a\n", "z\n", 1)
        old, new = git_lines(before), git_lines(after)
        self.assertEqual(scores(before, after, old, new, edit_regions(old, new)), (0, 1, 1))

    def test_insertions_at_file_edges(self):
        repeated = "a\nb\nc\n"
        text = repeated + "".join(f"separator {i}\n" for i in range(10)) + repeated
        old = git_lines(text)
        for changed, expected_anchor in [("added\n" + text, 0), (text + "added\n", len(old))]:
            with self.subTest(anchor=expected_anchor):
                regions = edit_regions(old, git_lines(changed))
                self.assertEqual(regions[0][:2], (expected_anchor, expected_anchor))
                self.assertEqual(repeat_score(old, near_edit(old, regions)), 1)

    def test_repeats_must_intersect_an_extended_edit(self):
        repeated = "a\nb\nc\n"
        text = repeated + repeated + "".join(f"separator {i}\n" for i in range(15))
        old = git_lines(text)
        regions = edit_regions(old, git_lines(text + "added\n"))
        self.assertEqual(repeat_score(old, near_edit(old, regions)), 0)

    def test_end_of_file_marker_is_retained_in_raw_key(self):
        before = "a\nb\nc\na\nb\nc"
        after = before + "\n"
        old, new = git_lines(before), git_lines(after)
        regions = edit_regions(old, new)
        self.assertEqual(regions, [(5, 6, 5, 6)])
        self.assertEqual(scores(before, after, old, new, regions), (0, 1, 0))

    def test_carriage_return_is_retained(self):
        self.assertEqual(git_lines("a\r\nb\n"), ["a\r\n", "b\n"])


if __name__ == "__main__":
    unittest.main()
