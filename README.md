# CloudForge

**Find an address conflict before an AWS deployment.** A local SQLite inventory records private networks, suggests an unused /16, exports Terraform variables and checks a proposed plan against the reservation.

## Choose a scenario

| What could go wrong? | Tool | Example |
|---|---|---|
| A new lab could overlap the office network | Reserve and suggest | A small existing /24 can rule out an entire /16. |
| An address was mistyped in a Terraform variable | Export | Generate the variable file directly from the reservation. |
| A plan could replace the existing VPC | Review | Check the planned CIDRs and flag any delete or replacement before applying. |

## Can we connect two branches without overlapping the next lab?

Export your network spreadsheet as UTF-8 CSV with a header of `name,cidr` or `name,cidr,note`. Use one named RFC 1918 IPv4 network per row. Quote notes containing commas. Start with [this two-branch example](examples/networks.csv) and a fresh database.

```sh
python3 registry.py --db branches.sqlite import examples/networks.csv
python3 registry.py --db branches.sqlite import examples/networks.csv --apply
python3 registry.py --db branches.sqlite list
python3 registry.py --db branches.sqlite suggest
```

Preview checks both rows and saves zero. Applying saves both. The office and warehouse each occupy part of a different /16, so the next available candidate is **10.2.0.0/16**. A suggestion does not reserve the block. It only reflects networks recorded in this database.

Preview opens an existing inventory read-only or uses memory when the path is missing. Check your database path before applying. Apply rechecks under a SQLite write lock and adds all rows together. It never replaces existing reservations. Repeating the import reports duplicate names. For conflicts, inspect the line number and reason, fix the spreadsheet and preview again.

| Exit code | Meaning |
|---|---|
| 0 | Clean preview or successful commit |
| 1 | Row validation failed. No reservations added |
| 2 | Invalid arguments, unreadable file, malformed CSV or database error |

The commands run locally without AWS credentials. Keep real inventory files and notes out of source control.

## Reproduce an overlap offline

Use Python 3.11+ and an empty working inventory. These commands need no credentials.

```sh
python3 registry.py reserve office 10.0.40.0/24
python3 registry.py reserve lab 10.0.0.0/16
```

The second command should fail. A /16 containing even one reserved /24 cannot be assigned in full.

```sh
python3 registry.py suggest
python3 registry.py reserve lab 10.1.0.0/16
python3 registry.py list
python3 registry.py export lab lab.tfvars.json
python3 preview.py 10.1.0.0/16
python3 -m unittest -v
```

| Zone | Public subnet | Private subnet |
|---|---|---|
| 1 | 10.1.0.0/24 | 10.1.2.0/24 |
| 2 | 10.1.1.0/24 | 10.1.3.0/24 |

## Design

- **Inventory** accepts aligned RFC 1918 blocks. A SQLite immediate transaction serializes overlap checks and inserts. The first-fit suggestion is advisory. Reserve rechecks conflicts before writing.
- **Terraform** accepts aligned 10.x.0.0/16 networks. The export validates compatibility and refuses to overwrite files. The default region is ap-south-1. Two standard availability zones are selected in the current account.
- **Routing** gives only the public pair a default route to the internet gateway. Automatic public address assignment stays disabled. The private pair inherits the VPC main table. The module provisions no instances or NAT gateways.
- **Review** fails closed on a missing or malformed Terraform plan, verifies the expected nine managed resources, CIDRs, explicit disabled public-IP assignment and the single IPv4 default route, and rejects unexpected managed addresses or destructive actions. Findings produce exit code 1; invalid files or arguments produce exit code 2.

## Review an AWS plan

Terraform 1.5+ needs internet access for provider installation. Use externally configured credentials for a dedicated sandbox before running plan.

```sh
terraform init
terraform validate
terraform plan -var-file=lab.tfvars.json -out=lab.tfplan
terraform show -json lab.tfplan > lab.tfplan.json
python3 review.py lab lab.tfplan.json
```

The [workflow](.github/workflows/validate.yml) runs local tests and Terraform validation. It never applies a plan. Applying separately may incur charges.

## Boundaries

Inventory is local to one SQLite file. Supply `--db PATH` before registry subcommands to isolate environments. A suggestion only reflects networks you registered. No AWS discovery or cross-account locking is implied. Review rejects unrecognized managed resources, nested modules, incomplete/errored plans, unknown subnet CIDRs or public-IP attributes, unexpected route destinations/targets and unapproved resource actions. It does not prove that an unknown gateway, VPC or subnet ID resolves to the intended resource; inspect configuration references and provider behavior before any apply. Keep plan files, state and inventory private.

## Allocate multiple network sizes safely (VLSM)

Use a CSV with name,prefix or name,prefix,note. CloudForge plans larger
aligned blocks first and reuses the smallest available fitting block instead
of enumerating individual IP addresses. The report distinguishes total free
capacity from the largest contiguous aligned network.

    python3 registry.py --db workspace.sqlite allocate examples/demands.csv --pool 10.20.0.0/22

Inspect the proposed CIDRs and copy the returned plan_id. To reserve all of
them in one local transaction, repeat the command:

    python3 registry.py --db workspace.sqlite allocate examples/demands.csv --pool 10.20.0.0/22 --apply --expect-plan PLAN_ID

Replace PLAN_ID with the exact digest from the preview. A concurrent inventory
change or changed demands invalidates the plan, saving zero reservations.
Re-preview rather than applying a stale plan. Preview saves zero reservations
and does not create the database. An unsuccessful plan returns exit code 1;
file/argument/database errors return 2. This workflow does not create AWS
resources; Terraform export continues to require a compatible /16.

Read docs/ipam-design.md for architecture, tradeoffs, priority backlog and
measured local benchmark results. Run python benchmark_allocator.py to
reproduce the synthetic 2,000-demand capacity and non-overlap benchmark.

### Plan review boundary

The reviewer is scoped to this exact module layout; plans that deliberately add
managed resources require an explicit policy update. It accepts Terraform plan
JSON format major version 1 and rejects nested modules and unexpected changes.
An unknown internet gateway ID on a create is allowed, but an explicit non-IGW
target is rejected. Unknown subnet CIDR/public IP flags are blocked. Unit
fixtures exercise malformed plans, nested resources, destructive actions,
unknown values and alternate route targets; they do not validate actual AWS
credentials or provider output. No apply is performed.
