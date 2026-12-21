"""Transactional IP address management for CloudForge workspaces."""
import argparse
import csv
import ipaddress
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from preview import layout
from allocator import plan_allocations, read_demands


def private_network(name, cidr):
    network = ipaddress.IPv4Network(cidr)
    if not name.strip() or not network.is_private or not any(network.subnet_of(
            ipaddress.IPv4Network(block)) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Use a named RFC 1918 allocation")
    return network


def register(db, name, cidr, note=""):
    report = reserve_batch(db, [(1, name, cidr, note)], apply=True)
    if report["errors"]:
        raise ValueError(report["errors"][0]["reason"])


def read_inventory(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader, [])
        if header not in (["name", "cidr"], ["name", "cidr", "note"]):
            raise ValueError("Expected name,cidr or name,cidr,note")
        rows = []
        for fields in reader:
            if not fields:
                continue
            if len(fields) != len(header):
                raise ValueError(f"Wrong column count on line {reader.line_num}")
            name, cidr, *note = [value.strip() for value in fields]
            rows.append((reader.line_num, name, cidr, note[0] if note else ""))
        if not rows:
            raise ValueError("No networks to import")
        return rows


def reserve_batch(db, rows, *, apply=False):
    errors, pending = [], []
    with db:
        # Recheck the entire inventory under a write lock on each apply.
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        networks = {name: ipaddress.IPv4Network(cidr) for name, cidr in
                    db.execute("SELECT name, cidr FROM allocations")}
        for line, name, cidr, note in rows:
            try:
                block = private_network(name, cidr)
                if name in networks:
                    raise ValueError(f"Name already reserved: {name}")
                for owner, existing in networks.items():
                    if block.overlaps(existing):
                        raise ValueError(f"{block} overlaps {owner} ({existing})")
            except ValueError as error:
                errors.append({"line": line, "name": name, "reason": str(error)})
                continue
            networks[name] = block
            pending.append((name, str(block), note))
        if apply and not errors:
            db.executemany("INSERT INTO allocations(name,cidr,note) VALUES(?,?,?)", pending)
    return {"mode": "apply" if apply else "preview", "checked": len(rows),
            "saved": len(pending) if apply and not errors else 0, "errors": errors}


def allocate_batch(db, pool, demands, *, apply=False, expect_plan=None):
    if apply and not expect_plan:
        raise ValueError("Apply requires a preview plan ID (--expect-plan)")
    if not apply and expect_plan:
        raise ValueError("--expect-plan requires --apply")
    # IMMEDIATE serializes allocation planning and insertion. A preview is a
    # read transaction, so it sees one consistent snapshot without writing.
    with db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        inventory = dict(db.execute("SELECT name, cidr FROM allocations"))
        report = plan_allocations(pool, inventory, demands)
        report["mode"] = "apply" if apply else "preview"
        if apply:
            if report["errors"] or report["plan_id"] != expect_plan:
                report["errors"].append({"reason": "Preview no longer matches inventory or demands; create a fresh preview"})
                report["assignments"] = []
                report["free_after"] = report["free_before"]
                report["plan_id"] = None
            else:
                db.executemany("INSERT INTO allocations(name,cidr,note) VALUES(?,?,?)",
                               [(row["name"], row["cidr"], row["note"]) for row in report["assignments"]])
                report["saved"] = len(report["assignments"])
    return report


def connect(path):
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS allocations(
        name TEXT PRIMARY KEY, cidr TEXT UNIQUE NOT NULL, note TEXT,
        reserved TEXT DEFAULT CURRENT_TIMESTAMP)""")
    return db


def recommend(db):
    used = [ipaddress.IPv4Network(row[0]) for row in db.execute("SELECT cidr FROM allocations")]
    for candidate in ipaddress.IPv4Network("10.0.0.0/8").subnets(new_prefix=16):
        if not any(candidate.overlaps(block) for block in used):
            return str(candidate)
    raise ValueError("No free /16 remains in 10.0.0.0/8")


def export(db, name, destination):
    row = db.execute("SELECT cidr FROM allocations WHERE name=?", (name,)).fetchone()
    if not row:
        raise ValueError("Unknown allocation")
    list(layout(row[0]))  # Validate against the Terraform module's stricter contract.
    with Path(destination).open("x") as output:
        json.dump({"network": row[0]}, output, indent=2)
        output.write("\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", default="inventory.sqlite")
    commands = p.add_subparsers(dest="action", required=True)
    reserve = commands.add_parser("reserve")
    reserve.add_argument("name")
    reserve.add_argument("cidr")
    reserve.add_argument("--note", default="")
    batch = commands.add_parser("import", help="Check CSV reservations before saving")
    batch.add_argument("file", type=Path)
    batch.add_argument("--apply", action="store_true", help="Save only if every row passes")
    allocate = commands.add_parser("allocate", help="Plan a batch of variable-size network reservations")
    allocate.add_argument("file", type=Path)
    allocate.add_argument("--pool", required=True)
    allocate.add_argument("--apply", action="store_true")
    allocate.add_argument("--expect-plan", help="Exact plan ID returned by the preview")
    commands.add_parser("list")
    commands.add_parser("suggest")
    write = commands.add_parser("export")
    write.add_argument("name")
    write.add_argument("file")
    args = p.parse_args()
    try:
        if args.action in ("import", "allocate"):
            rows = read_inventory(args.file) if args.action == "import" else read_demands(args.file)
            if args.action == "allocate" and bool(args.expect_plan) != args.apply:
                raise ValueError("--apply and --expect-plan must be provided together")
            path = Path(args.db)
            if args.apply:
                connection = connect(path)
            elif path.exists():
                connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            else:
                connection = connect(":memory:")
            with closing(connection) as db:
                report = (reserve_batch(db, rows, apply=args.apply) if args.action == "import" else
                          allocate_batch(db, args.pool, rows, apply=args.apply, expect_plan=args.expect_plan))
            print(json.dumps(report, indent=2))
            raise SystemExit(int(bool(report["errors"])))
        with closing(connect(args.db)) as db:
            if args.action == "reserve":
                register(db, args.name, args.cidr, args.note)
            elif args.action == "list":
                for row in db.execute("SELECT name,cidr,note,reserved FROM allocations ORDER BY name"):
                    print(*row, sep=" · ")
            elif args.action == "suggest":
                print(recommend(db))
            else:
                export(db, args.name, args.file)
    except (OSError, ValueError, sqlite3.Error, csv.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
