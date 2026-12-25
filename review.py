"""Fail-closed review of the managed resources in a CloudForge Terraform plan."""
import argparse
import json
from pathlib import Path
from contextlib import closing

from preview import layout
from registry import connect


def review(plan, network):
    expected = {f'aws_subnet.lab["{name}"]': cidr for name, _, cidr in layout(network)}
    expected["aws_vpc.lab"] = network
    associations = {f'aws_route_table_association.public["public-{i}"]' for i in (1, 2)}
    allowed = set(expected) | associations | {"aws_internet_gateway.edge", "aws_route_table.public"}
    issues = []
    if not isinstance(plan, dict):
        return ["Plan must be a JSON object"]
    if not isinstance(plan.get("format_version"), str) or plan["format_version"].split(".")[0] != "1":
        issues.append("Missing or unsupported plan format version")
    if plan.get("errored") is True or plan.get("complete") is False:
        issues.append("Plan reports an error or incomplete changes")
    try:
        root = plan["planned_values"]["root_module"]
        resources = root["resources"]
        changes = plan["resource_changes"]
        if not isinstance(resources, list) or not isinstance(changes, list):
            raise TypeError
        if root.get("child_modules"):
            issues.append("Nested modules are outside the reviewed layout")
        found = {}
        for r in resources:
            address = r["address"]
            if not isinstance(address, str) or address in found:
                issues.append("Duplicate or invalid planned resource address")
                continue
            mode = r.get("mode")
            values = r.get("values")
            if mode == "data":
                continue
            if mode != "managed" or not isinstance(values, dict):
                issues.append(f"Invalid planned resource {address}")
                continue
            found[address] = values
            if address not in allowed:
                issues.append(f"Unexpected managed resource {address}")
        for address in sorted(allowed - found.keys()):
            issues.append(f"Missing expected managed resource {address}")
        for address, cidr in expected.items():
            if address not in found:
                continue
            values = found[address]
            if values.get("cidr_block") != cidr:
                issues.append(f"{address} should use {cidr}")
            if address.startswith("aws_subnet.") and values.get("map_public_ip_on_launch") is not False:
                issues.append(f"Public IP assignment is enabled or unknown on {address}")
        if "aws_route_table.public" in found:
            routes = found["aws_route_table.public"].get("route")
            if not isinstance(routes, list) or len(routes) != 1 or not isinstance(routes[0], dict):
                issues.append("Public route table must contain exactly one known route")
            else:
                r = routes[0]
                if r.get("cidr_block") != "0.0.0.0/0":
                    issues.append("Public route must target the IPv4 default destination")
                if any(r.get(key) not in (None, "") for key in (
                    "nat_gateway_id", "transit_gateway_id", "network_interface_id",
                    "vpc_peering_connection_id", "egress_only_gateway_id", "instance_id",
                    "carrier_gateway_id", "local_gateway_id", "ipv6_cidr_block", "destination_prefix_list_id"
                )):
                    issues.append("Unexpected alternate route destination or target")
                gateway = r.get("gateway_id")
                # A newly created IGW ID may be unknown at plan time.
                if gateway is not None and (not isinstance(gateway, str) or not gateway.startswith("igw-")):
                    issues.append("Public route does not identify an internet gateway")
        seen = set()
        for entry in changes:
            address, mode = entry["address"], entry["mode"]
            actions = entry["change"]["actions"]
            if not isinstance(address, str) or address in seen:
                issues.append("Duplicate or invalid change address")
                continue
            seen.add(address)
            if mode == "data":
                if actions not in (["read"], ["no-op"]):
                    issues.append(f"Unexpected data action for {address}")
                continue
            if mode != "managed" or address not in allowed:
                issues.append(f"Unexpected changed managed resource {address}")
            if actions not in (["no-op"], ["create"], ["update"]):
                issues.append(f"Unapproved action for {address}")
            unknown = entry["change"].get("after_unknown", {})
            if not isinstance(unknown, dict):
                issues.append(f"Unknown values for {address}")
            elif address in expected and (unknown.get("cidr_block") or
                     (address.startswith("aws_subnet.") and unknown.get("map_public_ip_on_launch"))):
                issues.append(f"Security-relevant values unknown for {address}")
    except (KeyError, TypeError, ValueError, AttributeError):
        issues.append("Malformed or incomplete plan structure")
    return issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("plan", type=Path)
    parser.add_argument("--db", default="inventory.sqlite")
    args = parser.parse_args()
    try:
        with closing(connect(args.db)) as db:
            row = db.execute("SELECT cidr FROM allocations WHERE name=?", (args.name,)).fetchone()
        if not row:
            parser.error("Unknown reservation")
        if args.plan.stat().st_size > 32 * 1024 * 1024:
            parser.error("Plan exceeds 32 MiB")
        findings = review(json.loads(args.plan.read_text()), row[0])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"reservation": args.name, "findings": findings}, indent=2))
    raise SystemExit(int(bool(findings)))
