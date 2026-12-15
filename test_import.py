import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from registry import connect, register, reserve_batch


class InventoryImport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.db = self.folder / "team inventory.sqlite"
        self.source = self.folder / "input.csv"

    def invoke(self, body, *args, code=0):
        self.source.write_text(body, encoding="utf-8-sig")
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("registry.py")),
                                 "--db", str(self.db), "import", str(self.source), *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout) if code != 2 else result.stderr

    def test_preview_and_apply(self):
        data = 'name,cidr,note\nbranch,10.8.0.0/16,"West, office"\nlab,172.16.0.0/16,\n'
        self.assertEqual(self.invoke(data)["saved"], 0)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.invoke(data, "--apply")["saved"], 2)
        self.assertEqual(len(self.invoke(data, code=1)["errors"]), 2)
        db = connect(self.db)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT note FROM allocations WHERE name='branch'").fetchone()[0],
                         "West, office")

    def test_rechecks_after_another_reservation(self):
        data = "name,cidr\nlab,10.1.0.0/16\nbranch,10.2.0.0/16\n"
        self.invoke(data)
        db = connect(self.db)
        self.addCleanup(db.close)
        register(db, "office", "10.2.7.0/24")
        report = self.invoke(data, "--apply", code=1)
        self.assertEqual(report["errors"][0]["line"], 3)
        self.assertIn("office", report["errors"][0]["reason"])
        self.assertEqual(db.execute("SELECT name FROM allocations").fetchall(), [("office",)])

    def test_batch_conflicts_and_invalid_addresses(self):
        report = self.invoke("name,cidr\na,10.1.0.0/16\nb,10.1.1.0/24\na,10.3.0.0/16\n"
                             "c,8.8.8.0/24\nd,10.0.0.1/24\n", "--apply", code=1)
        self.assertEqual([e["line"] for e in report["errors"]], [3, 4, 5, 6])
        self.assertEqual(report["saved"], 0)

    def test_invalid_files(self):
        for data in ("", "name,cidr\n", "name,cidr\na\n", "name,cidr\n\"bad"):
            self.invoke(data, "--apply", code=2)
            self.assertFalse(self.db.exists())

    def test_database_error_rolls_back_first_insert(self):
        db = connect(self.db)
        self.addCleanup(db.close)
        db.execute("""CREATE TRIGGER fail BEFORE INSERT ON allocations WHEN NEW.name='b'
                      BEGIN SELECT RAISE(ABORT,'failed'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            reserve_batch(db, [(2,'a','10.0.0.0/16',''), (3,'b','10.1.0.0/16','')], apply=True)
        self.assertEqual(db.execute("SELECT count(*) FROM allocations").fetchone()[0], 0)
