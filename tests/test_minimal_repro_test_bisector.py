import contextlib
import io
import json
import os
import tempfile
import unittest
from minimal_repro_test_bisector import (
    BisectError,
    BisectMode,
    ReproBisectEngine,
    Verdict,
)
from minimal_repro_test_bisector.cli import main


class TestMinimalReproTestBisector(unittest.TestCase):
    def test_ddmin_isolates_minimal_two_line_interaction(self):
        lines = [f"stmt_{i}" for i in range(32)]
        lines[5] = "ALLOC_BUF"
        lines[24] = "FREE_TWICE"
        engine = ReproBisectEngine()
        res = engine.ddmin(
            lines,
            lambda sub: Verdict.FAIL if ("ALLOC_BUF" in sub and "FREE_TWICE" in sub) else Verdict.PASS,
        )
        self.assertEqual(res.mode, BisectMode.DDMIN)
        self.assertEqual(res.minimal_items, ["ALLOC_BUF", "FREE_TWICE"])
        self.assertEqual(res.minimal_indices, (5, 24))
        self.assertTrue(res.one_minimal_verified)
        self.assertGreater(res.reduction_ratio, 0.9)

    def test_ddmin_lines_handles_multiline_text_and_memoization(self):
        text = "\n".join(["a = 1", "b = 2", "c = 1/0", "d = 4", "e = 5", "f = 6"])
        calls = 0

        def oracle(candidate: str) -> bool:
            nonlocal calls
            calls += 1
            return "1/0" in candidate

        res = ReproBisectEngine().ddmin_lines(text, oracle)
        self.assertEqual(res.minimal_items, ["c = 1/0"])
        self.assertEqual(res.total_probes, calls)
        self.assertGreaterEqual(res.cache_hits, 0)

    def test_commit_bisect_finds_exact_first_bad_step_with_unresolved_skip(self):
        steps = [f"commit_{i}" for i in range(20)]
        # Commit 13 introduces bug; commit 9 fails to build (UNRESOLVED).
        def oracle(_step: str, idx: int) -> Verdict:
            if idx == 9:
                return Verdict.UNRESOLVED
            return Verdict.FAIL if idx >= 13 else Verdict.PASS

        res = ReproBisectEngine().bisect_steps(steps, oracle)
        self.assertEqual(res.mode, BisectMode.COMMIT_BISECT)
        self.assertEqual(res.first_bad_index, 13)
        self.assertEqual(res.last_good_index, 12)
        self.assertEqual(res.minimal_items, ["commit_13"])

    def test_respects_max_probes_budget(self):
        items = list(range(64))
        res = ReproBisectEngine().ddmin(
            items,
            lambda sub: Verdict.FAIL if 17 in sub else Verdict.PASS,
            max_probes=5,
        )
        self.assertTrue(res.budget_exhausted)
        self.assertEqual(res.total_probes, 5)
        self.assertIn(17, res.minimal_items)

    def test_rejects_empty_or_non_failing_inputs(self):
        engine = ReproBisectEngine()
        with self.assertRaises(BisectError):
            engine.ddmin([], lambda _: Verdict.FAIL)
        with self.assertRaises(BisectError):
            engine.ddmin([1, 2, 3], lambda _: Verdict.PASS)
        with self.assertRaises(BisectError):
            engine.bisect_steps(["c0", "c1"], lambda _s, _i: Verdict.PASS)

    def test_cli_ddmin_and_bisect_modes(self):
        buf1 = io.StringIO()
        with contextlib.redirect_stdout(buf1):
            rc1 = main([])
        self.assertEqual(rc1, 0)
        d1 = json.loads(buf1.getvalue())
        self.assertEqual(d1["minimal_items"], ["SET_ENV=broken", "CALL_HANDLER()"])

        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
            fh.write("\n".join(f"step_{i}" for i in range(10)))
            path = fh.name
        try:
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = main(["--mode", "bisect", "--file", path, "--bad-index", "6"])
            self.assertEqual(rc2, 0)
            d2 = json.loads(buf2.getvalue())
            self.assertEqual(d2["first_bad_index"], 6)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
