"""Two fresh ingests must produce the same graph hash."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from principle.db import GraphDB
from tests.support import run_ingest


class DeterminismTest(unittest.TestCase):
    def test_ingest_twice_same_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first_path = Path(tmp) / "one.db"
            second_path = Path(tmp) / "two.db"
            first = run_ingest(first_path, jobs=4)
            second = run_ingest(second_path, jobs=2)

            self.assertEqual(first["graph_hash"], second["graph_hash"])
            self.assertEqual(first["nodes"], second["nodes"])
            self.assertEqual(first["edges"], second["edges"])

            with GraphDB(first_path).open() as db:
                first_dump = db.norm_dump()
            with GraphDB(second_path).open() as db:
                second_dump = db.norm_dump()
            self.assertEqual(first_dump, second_dump)
            self.assertTrue(first_dump)


if __name__ == "__main__":
    unittest.main()
