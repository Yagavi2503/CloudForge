"""Compare the planned CloudForge root module with its reserved layout."""
import argparse
import json
from pathlib import Path
from contextlib import closing

from preview import layout
from registry import connect


def review(plan, network):
    expected = {f'aws_subnet.lab["{name}"]': cidr for name, _, cidr in layout(network)}
    expected["aws_vpc.lab"] = network
    issues = []
    root = plan.get("planned_values", {}).get("root_module", {})
    resources = {r["address"]: r.get("values", {}) for r in root.get("resources", [])}
    for address, cidr in expected.items():
        if resources.get(address, {}).get("cidr_block") != cidr:
            issues.append(f"{address} should use {cidr}")
    for address, values in resources.items():
        if address.startswith("aws_subnet.") and address not in expected:
            issues.append(f"Unexpected subnet {address}")
        if address.startswith("aws_subnet.") and values.get("map_public_ip_on_launch"):
            issues.append(f"Unexpected public IP assignment on {address}")
    for change in plan.get("resource_changes", []):
        if "delete" in change["change"]["actions"]:
            issues.append(f"Deletion or replacement of {change['address']}")
    return issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("plan", type=Path)
    parser.add_argument("--db", default="inventory.sqlite")
    args = parser.parse_args()
    with closing(connect(args.db)) as db:
        row = db.execute("SELECT cidr FROM allocations WHERE name=?", (args.name,)).fetchone()
    if not row:
        parser.error("Unknown reservation")
    findings = review(json.loads(args.plan.read_text()), row[0])
    print(json.dumps({"reservation": args.name, "findings": findings}, indent=2))
    raise SystemExit(int(bool(findings)))
