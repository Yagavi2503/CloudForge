import json
import tempfile
import unittest
from pathlib import Path
from registry import connect, export, recommend, register


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        register(self.db, "office", "10.0.40.0/24")

    def test_both_directions(self):
        for network in ("10.0.0.0/16", "10.0.40.128/25", "10.0.40.0/24", "8.8.8.0/24"):
            with self.assertRaises(ValueError):
                register(self.db, "candidate", network)
        self.assertEqual(recommend(self.db), "10.1.0.0/16")

    def test_full_pool(self):
        with self.db:
            self.db.execute("DELETE FROM allocations")
        register(self.db, "corp", "10.0.0.0/8")
        with self.assertRaises(ValueError):
            recommend(self.db)

    def test_export(self):
        register(self.db, "lab", recommend(self.db))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lab.tfvars.json"
            export(self.db, "lab", path)
            self.assertEqual(json.loads(path.read_text()), {"network": "10.1.0.0/16"})
            with self.assertRaises(FileExistsError):
                export(self.db, "lab", path)
            with self.assertRaises(ValueError):
                export(self.db, "office", path)
