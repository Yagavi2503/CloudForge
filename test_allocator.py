import ipaddress
import json
import random
import sqlite3
import sys
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from allocator import free_ranges, plan_allocations
from registry import allocate_batch, connect, register


class AllocatorTests(unittest.TestCase):
    def test_mixed_prefixes_deterministic_no_overlap(self):
        inventory = {"occupied": "10.5.0.0/25", "outside": "192.168.0.0/16"}
        requests = [(2, "ops", 26, ""), (3, "db", 25, ""), (4, "web", 24, "")]
        plan = plan_allocations("10.5.0.0/22", inventory, requests)
        self.assertFalse(plan["errors"])
        self.assertEqual(plan, plan_allocations("10.5.0.0/22", inventory, list(reversed(requests))))
        assigned = [ipaddress.IPv4Network(row["cidr"]) for row in plan["assignments"]]
        self.assertEqual([n.prefixlen for n in assigned], [24, 25, 26])
        for i, first in enumerate(assigned):
            self.assertFalse(first.overlaps(ipaddress.IPv4Network(inventory["occupied"])))
            self.assertTrue(all(not first.overlaps(second) for second in assigned[i + 1:]))
        self.assertEqual(plan["free_before"]["addresses"] - plan["free_after"]["addresses"],
                         sum(n.num_addresses for n in assigned))

    def test_fragmentation_is_not_total_capacity(self):
        plan = plan_allocations("10.0.0.0/24",
            {"a": "10.0.0.0/26", "b": "10.0.0.128/26"},
            [(2, "big", 25, "")])
        self.assertEqual(plan["free_before"]["addresses"], 128)
        self.assertEqual(plan["free_before"]["largest_free_prefix"], "/26")
        self.assertTrue(plan["errors"])
        self.assertEqual(plan["assignments"], [])
        self.assertIsNone(plan["plan_id"])
        self.assertEqual(plan["free_after"], plan["free_before"])

    def test_free_interval_reference(self):
        rng = random.Random(83)
        pool = ipaddress.IPv4Network("10.9.0.0/24")
        addresses = set(range(int(pool.network_address), int(pool.broadcast_address) + 1))
        for _ in range(100):
            used = [ipaddress.IPv4Network((rng.choice(tuple(addresses)), rng.randint(26, 32)), strict=False)
                    for _ in range(rng.randint(0, 20))]
            expected = addresses - {int(addr) for block in used for addr in block}
            blocks = list(free_ranges(pool, used))
            actual = {int(addr) for block in blocks for addr in block}
            self.assertEqual(actual, expected)
            self.assertEqual(sum(block.num_addresses for block in blocks), len(actual))

    def test_bad_inputs(self):
        for rows in ([(1,"x",23,"")], [(1,"x",33,"")], [(1,"x",True,"")],
                     [(1,"x",26,""), (2,"x",27,"")], [(1,"existing",28,"")]):
            result = plan_allocations("10.0.0.0/24", {"existing": "10.0.0.0/29"}, rows)
            self.assertTrue(result["errors"])
            self.assertIsNone(result["plan_id"])
        for pool in ("8.8.8.0/24", "10.0.0.1/24", "2001:db8::/32"):
            with self.assertRaises(ValueError):
                plan_allocations(pool, {}, [(1, "x", 28, "")])

    def test_concurrent_apply_one_winner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inventory.db"
            with connect(path) as db:
                first = [(2, "first", 24, "")]
                second = [(2, "second", 24, "")]
                p1 = allocate_batch(db, "10.5.0.0/24", first)["plan_id"]
                p2 = allocate_batch(db, "10.5.0.0/24", second)["plan_id"]
            db.close()
            ready = threading.Barrier(2)
            def worker(rows, plan_id):
                db = connect(path)
                try:
                    ready.wait(timeout=3)
                    return allocate_batch(db, "10.5.0.0/24", rows, apply=True, expect_plan=plan_id)
                finally:
                    db.close()
            with ThreadPoolExecutor(max_workers=2) as executor:
                reports = [executor.submit(worker, rows, plan) for rows, plan in [(first, p1), (second, p2)]]
                results = [task.result(timeout=10) for task in reports]
            self.assertEqual(sorted(report["saved"] for report in results), [0, 1])
            db = connect(path)
            self.assertEqual(db.execute("SELECT count(*) FROM allocations").fetchone()[0], 1)
            db.close()

    def test_inventory_and_demand_drift_rejected(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        rows = [(2, "test", 24, "")]
        plan = allocate_batch(db, "10.0.0.0/16", rows)
        changed = allocate_batch(db, "10.0.0.0/16", [(2, "test", 24, "changed")],
                                 apply=True, expect_plan=plan["plan_id"])
        self.assertEqual(changed["saved"], 0)
        register(db, "other", "10.1.0.0/24")
        stale = allocate_batch(db, "10.0.0.0/16", rows, apply=True, expect_plan=plan["plan_id"])
        self.assertEqual(stale["saved"], 0)
        self.assertEqual(db.execute("SELECT name FROM allocations").fetchall(), [("other",)])

    def test_apply_rolls_back_entire_batch(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TRIGGER fail BEFORE INSERT ON allocations WHEN NEW.name='b' BEGIN SELECT RAISE(ABORT,'failed'); END")
        rows = [(2, "a", 26, ""), (3, "b", 26, "")]
        preview = allocate_batch(db, "10.0.0.0/24", rows)
        with self.assertRaises(sqlite3.IntegrityError):
            allocate_batch(db, "10.0.0.0/24", rows, apply=True, expect_plan=preview["plan_id"])
        self.assertEqual(db.execute("SELECT count(*) FROM allocations").fetchone()[0], 0)

    def test_cli_preview_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dbpath = folder/"inventory.db"
            path = folder/"demands.csv"
            path.write_text("name,prefix,note\nlab,24,hello\nops,26,world\n")
            command = [sys.executable, str(Path(__file__).with_name("registry.py")), "--db", str(dbpath),
                       "allocate", str(path), "--pool", "10.0.0.0/22"]
            preview = subprocess.run(command, capture_output=True, text=True, check=True)
            plan = json.loads(preview.stdout)
            self.assertFalse(dbpath.exists())
            missing = subprocess.run(command+["--apply"], capture_output=True, text=True)
            self.assertEqual(missing.returncode, 2)
            self.assertFalse(dbpath.exists())
            applied = subprocess.run(command+["--apply","--expect-plan",plan["plan_id"]],
                                     capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(applied.stdout)["saved"], 2)
            replay = subprocess.run(command+["--apply","--expect-plan",plan["plan_id"]],
                                    capture_output=True, text=True)
            self.assertEqual(replay.returncode, 1)
            self.assertEqual(json.loads(replay.stdout)["saved"], 0)


if __name__ == "__main__":
    unittest.main()
