# ADR: deterministic variable-length network allocation

## Problem and priority
Explicit reservations and a single fixed-size /16 suggestion work for
individual projects, but teams often need several aligned networks of
different sizes in a fragmented pool. Choosing free addresses one at a time
creates conflicts and wastes planning effort. We prioritize:

1. Atomic, reproducible multi-network allocation with safeguards against stale
   previews (implemented here).
2. Strict, structured Terraform plan policy checks for unknown values,
   resource identities, unsafe routes and replacements (next).
3. A durable audit journal and reservation lifecycle, with explicit ownership
   and release approval.
4. Read-only cloud inventory reconciliation, only after local behavior is
   validated. Do not auto-apply infrastructure changes.

## Design
The registry takes a consistent snapshot of the inventory. The allocator
clips occupied intervals to the chosen IPv4 pool, subtracts them from the
pool, and converts gaps to maximal aligned CIDR blocks. This avoids iterating
over all individual addresses. Free blocks are held in min-heaps by prefix
length. Demands are sorted largest-first, then by name. Each demand takes the
smallest fitting block; splitting yields usable sibling blocks. Address order
breaks ties deterministically. This is a practical best-fitting heuristic for
aligned power-of-two demands, not a general optimization model for topology,
routing affinity, availability zones or future expansion.

A preview includes total free addresses, largest available aligned block,
free-block counts by prefix, assignments and a canonical SHA-256 plan ID
covering pool, inventory names/CIDRs, demand names/prefixes/notes and selected
assignments. The ID verifies consistency, not authenticity; it is neither
a secret nor access token. Changes anywhere in the inventory conservatively
invalidate a previous preview, even if a different pool was modified.

Applying requires that exact preview ID. SQLite BEGIN IMMEDIATE serializes
competing allocation writers; the allocator recomputes the plan from the
current snapshot and rejects a changed plan ID. Inserts occur in the same
transaction; failure rolls back every insert. A preview never creates a missing
database; if applying a stale token to a missing database, an empty schema may
be created, but zero reservations are saved. There is no claim of locking
across unrelated SQLite files or cloud accounts.

## Local benchmark
Reproduce with:

    python benchmark_allocator.py

On Python 3.12.16 in the development container, five runs of one synthetic /8
pool (16,777,216 addresses), 1,024 existing reservations, and 2,000 mixed-size
demands gave a median pure-planner latency of 33.23 ms (range 29.35–45.68 ms).
All runs produced the same plan ID and passed address conservation and
non-overlap checks. This is local synthetic algorithm timing, not cloud
throughput, database latency, production scale, or an SLA. The benchmark
does not enumerate the pool addresses.

Tests include 100 independently checked randomized small-pool interval cases,
fragmentation, mixed prefix assignments, invalid input, stale plan and
changed demand rejection, real simultaneous SQLite writers, atomic rollback,
and CLI preview/apply. Existing explicit reservations, import, preview, export
and plan-review behavior remain covered.

## Boundaries
The allocator reserves address ranges only, not AWS resources. It supports
aligned RFC 1918 IPv4 pools and prefixes through /32; AWS has additional
subnet constraints. The existing Terraform exporter still accepts only
compatible 10.x.0.0/16 allocations; mixed-size local reservations do not
automatically create Terraform modules. Inventory has no cross-file locking
or external discovery. Keep inventory and demand files private.
