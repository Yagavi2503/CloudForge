"""Repeatable offline capacity/correctness benchmark; not cloud throughput."""
import ipaddress
import json
import platform
import statistics
import time
from allocator import plan_allocations


def benchmark(repeats=5):
    pool = ipaddress.IPv4Network("10.0.0.0/8")
    # 1,024 existing nonoverlapping /24s spaced across a fragmented /8.
    inventory = {f"existing-{i:04d}": str(ipaddress.IPv4Network(
        (int(pool.network_address) + i * 32 * 256, 24))) for i in range(1024)}
    demands = [(i+2, f"request-{i:04d}", (24,25,26,27)[i % 4], "") for i in range(2000)]
    timings = []
    ids = set()
    for _ in range(repeats):
        start = time.perf_counter()
        report = plan_allocations(str(pool), inventory, demands)
        timings.append((time.perf_counter()-start)*1000)
        assert not report["errors"], report["errors"]
        ids.add(report["plan_id"])
        all_blocks = sorted([ipaddress.IPv4Network(value) for value in inventory.values()] +
                            [ipaddress.IPv4Network(row["cidr"]) for row in report["assignments"]],
                            key=lambda net: int(net.network_address))
        assert all(left.broadcast_address < right.network_address
                   for left,right in zip(all_blocks,all_blocks[1:]))
        assert report["free_before"]["addresses"] - report["free_after"]["addresses"] == sum(
            row["addresses"] for row in report["assignments"])
    assert len(ids) == 1
    return {"python": platform.python_version(), "pool_addresses": pool.num_addresses,
            "existing_reservations": len(inventory), "requests": len(demands),
            "repeats": repeats, "median_ms": round(statistics.median(timings),2),
            "minimum_ms": round(min(timings),2), "maximum_ms": round(max(timings),2),
            "no_overlap": True,"capacity_conserved": True,"deterministic": True,
            "scope": "local synthetic pure-planner benchmark; excludes database, CLI and cloud"}

if __name__ == "__main__":
    print(json.dumps(benchmark(),indent=2))
