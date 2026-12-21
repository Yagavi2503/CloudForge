"""Deterministic VLSM batch planning with optimistic plan verification.

The planner is pure: it works from an inventory snapshot and never discovers
networks, allocates cloud resources, or mutates a database. The registry
rechecks and commits its output under one SQLite write transaction.
"""
import csv
import hashlib
import heapq
import ipaddress
import json
from pathlib import Path

PRIVATE_POOLS = tuple(ipaddress.IPv4Network(value) for value in
                      ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_DEMANDS = 10_000
MAX_FILE_BYTES = 2_000_000


def pool_network(value):
    pool = ipaddress.IPv4Network(value)
    if not any(pool.subnet_of(parent) for parent in PRIVATE_POOLS):
        raise ValueError("Allocation pool must be an aligned RFC 1918 IPv4 network")
    return pool


def read_demands(path):
    path = Path(path)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Demand file exceeds 2 MB")
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader, [])
        if header not in (["name", "prefix"], ["name", "prefix", "note"]):
            raise ValueError("Expected name,prefix or name,prefix,note")
        rows = []
        for fields in reader:
            if not fields:
                continue
            if len(fields) != len(header):
                raise ValueError(f"Wrong column count on line {reader.line_num}")
            name, prefix, *note = [value.strip() for value in fields]
            # Explicit integer prefix, not a CIDR or a loosely parsed float.
            if not prefix.isascii() or not prefix.isdecimal() or len(prefix) > 2:
                raise ValueError(f"Invalid prefix on line {reader.line_num}")
            rows.append((reader.line_num, name, int(prefix), note[0] if note else ""))
            if len(rows) > MAX_DEMANDS:
                raise ValueError(f"At most {MAX_DEMANDS} demands per batch")
        if not rows:
            raise ValueError("No demands to allocate")
        return rows


def free_ranges(pool, used):
    """Return disjoint maximal CIDRs covering the unoccupied address space.

    Work with integer intervals, not individual IP addresses. Intersect with
    the selected pool; merge adjacent/overlapping intervals before subtraction.
    """
    lower, upper = int(pool.network_address), int(pool.broadcast_address)
    intervals = sorted(
        (max(lower, int(block.network_address)), min(upper, int(block.broadcast_address)))
        for block in used if block.overlaps(pool)
    )
    cursor = lower
    for start, end in intervals:
        if start > cursor:
            yield from ipaddress.summarize_address_range(
                ipaddress.IPv4Address(cursor), ipaddress.IPv4Address(start - 1))
        cursor = max(cursor, end + 1)
        if cursor > upper:
            return
    if cursor <= upper:
        yield from ipaddress.summarize_address_range(
            ipaddress.IPv4Address(cursor), ipaddress.IPv4Address(upper))


class FreePool:
    """Prefix-indexed min-heaps give deterministic, best-fitting allocations."""
    def __init__(self, blocks):
        self.heaps = [[] for _ in range(33)]
        for block in blocks:
            self.add(block)

    def add(self, block):
        heapq.heappush(self.heaps[block.prefixlen], int(block.network_address))

    def take(self, prefix):
        # Reuse the smallest available supernet that fits. If none is available,
        # no contiguous aligned block can satisfy the demand.
        for level in range(prefix, -1, -1):
            if not self.heaps[level]:
                continue
            address = heapq.heappop(self.heaps[level])
            block = ipaddress.IPv4Network((address, level))
            while block.prefixlen < prefix:
                block, spare = tuple(block.subnets(prefixlen_diff=1))
                self.add(spare)
            return block
        return None

    def summary(self):
        by_prefix = {f"/{prefix}": len(heap) for prefix, heap in enumerate(self.heaps) if heap}
        capacity = sum(len(heap) * (1 << (32 - prefix))
                       for prefix, heap in enumerate(self.heaps))
        largest = next((f"/{prefix}" for prefix, heap in enumerate(self.heaps) if heap), None)
        return {"addresses": capacity, "largest_free_prefix": largest,
                "free_blocks": sum(by_prefix.values()), "by_prefix": by_prefix}


def receipt(pool, inventory, demands, assignments):
    """Versioned canonical digest; consistency token, not identity/authentication."""
    payload = {
        "version": 1, "pool": str(pool),
        "inventory": sorted((name, str(block)) for name, block in inventory.items()),
        "demands": sorted((name, prefix, note) for _, name, prefix, note in demands),
        "assignments": sorted((row["name"], row["cidr"]) for row in assignments),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def plan_allocations(pool_cidr, inventory, demands):
    pool = pool_network(pool_cidr)
    if not demands or len(demands) > MAX_DEMANDS:
        raise ValueError(f"Supply 1 to {MAX_DEMANDS} demands")
    inventory = {name: ipaddress.IPv4Network(value) for name, value in inventory.items()}
    free = FreePool(free_ranges(pool, inventory.values()))
    before = free.summary()
    names = set(inventory)
    errors = []
    for line, name, prefix, _ in demands:
        if not name.strip() or name in names:
            errors.append({"line": line, "name": name, "reason": "Name is empty or already reserved/requested"})
        else:
            names.add(name)
        if type(prefix) is not int or not pool.prefixlen <= prefix <= 32:
            errors.append({"line": line, "name": name, "reason": f"Prefix must be {pool.prefixlen} to 32"})
    assignments = []
    if not errors:
        # Largest demand first prevents small requests from prematurely fragmenting
        # a large aligned block. Name order makes input row order irrelevant.
        for line, name, prefix, note in sorted(demands, key=lambda row: (row[2], row[1])):
            block = free.take(prefix)
            if block is None:
                errors.append({"line": line, "name": name, "reason": f"No contiguous /{prefix} remains in {pool}"})
                break
            assignments.append({"name": name, "cidr": str(block), "note": note,
                                "addresses": block.num_addresses})
    report = {"pool": str(pool), "requested": len(demands), "free_before": before,
              "free_after": free.summary() if not errors else before,
              "assignments": assignments if not errors else [], "errors": errors,
              "plan_id": None, "saved": 0}
    if not errors:
        report["plan_id"] = receipt(pool, inventory, demands, assignments)
    return report
