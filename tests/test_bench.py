"""Token benchmark tests: graph context must beat the file baseline."""

from __future__ import annotations

import unittest

from principle.bench import benchmark
from principle.query import QueryEngine
from tests.support import FIXTURE, FixtureIngestCase

ROOTS = {
    "core": FIXTURE / "core",
    "gen": FIXTURE / "gen",
    "app": FIXTURE / "app",
}
TASKS = ["core_add helper config", "config_get accessor", "gen_value bridge"]


class BenchTest(FixtureIngestCase):
    def test_graph_beats_baseline(self) -> None:
        db = self.open_db()
        try:
            engine = QueryEngine(db, roots=ROOTS)
            payload = benchmark(engine, "core_add helper config", budget=4000)
            self.assertGreater(payload["baseline"]["tokens"], 0)
            self.assertGreater(payload["graph"]["tokens"], 0)
            self.assertLess(payload["graph"]["tokens"], payload["baseline"]["tokens"])
            self.assertGreater(payload["reduction_pct"], 0)
            self.assertEqual(payload["task"], "core_add helper config")
            self.assertEqual(payload["budget"], 4000)
            self.assertTrue(payload["files"])
            self.assertTrue(payload["baseline_files"])
        finally:
            db.close()

    def test_three_tasks_repeatable(self) -> None:
        db = self.open_db()
        try:
            engine = QueryEngine(db, roots=ROOTS)
            for task in TASKS:
                first = benchmark(engine, task, budget=4000)
                second = benchmark(engine, task, budget=4000)
                self.assertEqual(first, second)
                self.assertGreater(first["baseline"]["files"], 0)
                self.assertEqual(first["task"], task)
                self.assertLessEqual(
                    first["graph"]["tokens"],
                    first["baseline"]["tokens"],
                    f"graph context larger than baseline for {task}",
                )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
