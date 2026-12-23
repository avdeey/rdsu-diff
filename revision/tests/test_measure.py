import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from analyze_main import signed_test, wilcoxon
from measure import diff, metrics, verify_patch


class MeasurementTests(unittest.TestCase):
    def test_patch_without_final_newlines_and_with_header_like_content(self):
        before, after = b"--- original", b"+++ changed"
        with TemporaryDirectory() as work:
            path = Path(work)
            (path / "before.c").write_bytes(before)
            (path / "after.c").write_bytes(after)
            patch = diff(path, "myers", ".c")
        self.assertEqual(metrics(patch), dict(L=9, E=2, h=1, added=1, deleted=1, context=0, service=7))
        verify_patch(patch, before, after, ".c")

    def test_truncated_hunk(self):
        with self.assertRaises(ValueError):
            metrics(b"@@ -1 +1 @@\n-old\n")

    def test_wilcoxon_zeros_and_ties(self):
        self.assertEqual(wilcoxon([0, 0]), (None, None))
        self.assertEqual(wilcoxon([0, 2, 2]), (0, 0.5))
        self.assertEqual(wilcoxon([0, -2, 2]), (1.5, 1))
        self.assertEqual(signed_test([1, 2, 3], 6), 0.25)


if __name__ == "__main__":
    unittest.main()
