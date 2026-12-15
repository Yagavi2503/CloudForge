"""Transactional IP address management for CloudForge workspaces."""
import argparse
import ipaddress
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from preview import layout


def register(db, name, cidr, note=""):
    network = ipaddress.IPv4Network(cidr)
    if not name.strip() or not network.is_private or not any(network.subnet_of(
            ipaddress.IPv4Network(block)) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Use a named RFC 1918 allocation")
    with db:
        db.execute("BEGIN IMMEDIATE")
        for owner, existing in db.execute("SELECT name, cidr FROM allocations"):
            if network.overlaps(ipaddress.IPv4Network(existing)):
                raise ValueError(f"{network} overlaps {owner} ({existing})")
        db.execute("INSERT INTO allocations(name,cidr,note) VALUES(?,?,?)",
                   (name, str(network), note))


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
    commands.add_parser("list")
    commands.add_parser("suggest")
    write = commands.add_parser("export")
    write.add_argument("name")
    write.add_argument("file")
    args = p.parse_args()
    try:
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
    except (OSError, ValueError, sqlite3.Error) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
