# warehouse-in-a-box

[![ci](https://github.com/andrew-myers-collab/warehouse-in-a-box/actions/workflows/ci.yml/badge.svg)](https://github.com/andrew-myers-collab/warehouse-in-a-box/actions/workflows/ci.yml)

## Problem

Four small tools each solve one warehouse problem: an X12 EDI validator, a pallet estimator, a GS1
label toolkit, and an event relay. A visitor cannot see how they fit into one order-to-ship flow.
This project is a Python orchestrator that runs synthetic orders through all four tools, from a 940
through a pick list, a pallet plan, pallet labels, and a 945 to shipment events. At every hand-off it
reconciles the case counts and reports a rule ID when they do not agree.

## Architecture

```mermaid
flowchart LR
    O[orders] -- "X12 940" --> V[x12-edi-validator]
    V -- "accepted 940s (held: 997)" --> P[pick list CSV]
    P -- "CSV via node adapter" --> W[pallet-wave-estimator]
    W -- "plan.json" --> G[gs1-toolkit-rs]
    G -- "SSCC labels + SVG" --> E[945 writer]
    E -- "X12 945" --> R[event-relay-go]
    R -- "HTTP POST, Idempotency-Key" --> X[receiver]
```

`docs/architecture.md` has the same flow with one paragraph per hand-off.

## Quick start

```sh
git clone https://github.com/andrew-myers-collab/warehouse-in-a-box
git clone https://github.com/andrew-myers-collab/x12-edi-validator
git clone https://github.com/andrew-myers-collab/pallet-wave-estimator
git clone https://github.com/andrew-myers-collab/gs1-toolkit-rs
git clone https://github.com/andrew-myers-collab/event-relay-go
cd warehouse-in-a-box
python demo.py                 # = python -m wib run --orders 6 --seed 7 --out demo-out
python -m wib doctor           # which siblings and toolchains were found
python -m wib stages           # stage inputs and outputs
python -m unittest discover -s tests -t .
```

Other options: `python -m wib run [--orders N] [--seed S] [--out DIR] [--require-all] [--format text|json]`.
`WIB_REPOS` names the folder that holds the four sibling repos (default `..`).
Exit codes: 0 = all stages that ran passed and every rule held; 1 = a stage failed or a rule fired;
2 = usage error, a sibling repo missing, or `--require-all` with a stage that would skip.

## Sample output

Real CI run (GitHub Actions, Linux, Python 3.14, `python -m wib run --require-all --out ci-out`):

```text
[1/6] orders     passed  6 orders, 19 lines, 940 files: 6
[2/6] edi-in     passed  5 accepted, 1 held (DEMO-ORD-1003: QTY001) -> 997 AK9*R
[3/6] wave       passed  pick list 14 lines, 10 pallets, 1 unplaced line
[4/6] labels     passed  10 SSCC labels, all valid
[5/6] edi-out    passed  5 x 945, 0 findings
[6/6] notify     passed  5 events, 2 retries, 0 dead letters
checks: XCHK001..XCHK007 held
```

Real local run on a machine without Go and Rust (`python demo.py`, exit code 0):

```text
[1/6] orders     passed  6 orders, 19 lines, 940 files: 6
[2/6] edi-in     passed  5 accepted, 1 held (DEMO-ORD-1003: QTY001) -> 997 AK9*R
[3/6] wave       passed  pick list 14 lines, 10 pallets, 1 unplaced line
[4/6] labels     SKIPPED (cargo not found)
[5/6] edi-out    passed  5 x 945, 0 findings
[6/6] notify     SKIPPED (go not found)
checks: 3 held (XCHK001, XCHK004, XCHK007), 4 skipped (XCHK002, XCHK003, XCHK005, XCHK006)
```

Each run also writes `run-report.json` and `run-report.md` to the output folder. The CI job uploads
`ci-out/` (with one label SVG per pallet) as the `ci-out` artifact.

## Hand-off table

| Stage | Tool | Input | Output | Check |
|---|---|---|---|---|
| orders | `wib/edi.py` | `data/items.csv`, seed | `orders/*.940`, `orders.csv` | - |
| edi-in | x12-edi-validator (Python import) | `orders/*.940` | `edi-in/result.json`, `*.997` | XCHK007 |
| wave | pallet-wave-estimator (Node) | accepted 940s | `wave/pick-list.csv`, `plan.json` | XCHK001 |
| labels | gs1-toolkit-rs (Rust binary) | `wave/plan.json` | `labels/labels.json`, `*.svg` | XCHK002, XCHK003 |
| edi-out | `wib/edi.py` + x12-edi-validator | `wave/plan.json`, accepted 940s | `edi-out/*.945` | XCHK004 |
| notify | event-relay-go (Go binary) | `edi-out/*.945`, `labels.json` | `notify/received.json`, `metrics.txt` | XCHK005, XCHK006 |

## Reconciliation rules

| ID | Fires when |
|---|---|
| XCHK001 | Cases in accepted 940s != pick-list cases, or pick-list cases != placed + unplaced cases. |
| XCHK002 | Number of SSCC labels != number of pallets, or an SSCC repeats. |
| XCHK003 | AI 37 on single-item labels + cases on mixed pallets != placed cases. |
| XCHK004 | 945 W12 shipped sum != placed cases of the order, or W12 difference != unplaced cases. |
| XCHK005 | Event line quantities != 945 shipped quantities, or an event never reached the receiver. |
| XCHK006 | The receiver answered 2xx to the same `Idempotency-Key` more than once. |
| XCHK007 | The held order shows up in a later stage. |
| STG001 | A stage command exits nonzero, times out (120 s), or prints output that does not parse. |

A rule whose stage did not run is `skipped`, not `held`.

## Running locally

`python -m wib doctor` shows what the run can use. The `labels` stage needs `cargo` and the
`notify` stage needs `go`. When one is missing, the stage prints `SKIPPED (cargo not found)` and the
rules that need its output are skipped too. `edi-out` needs only Python, but it uses the pallet plan,
so it skips when `node` is missing. `--require-all` turns a skip into exit code 2.

## Design notes

- The siblings are called through their public interfaces only: a Python import, a Node script,
  and two compiled binaries. No sibling logic is copied: no X12 validator, no pallet math, and no
  GS1 check digit code lives in `wib/`.
- Each stage writes its own folder and reads files from earlier stage folders, so you can open
  every hand-off file after a run.
- The Rust and Go tools are built once per run (`cargo build --release`, `go build -o`), never with
  `cargo run` or `go run` in a loop.
- The relay and the receiver bind to `127.0.0.1` on free ports. The relay stops in a `finally`
  block (`terminate`, then `kill` after 5 s).
- Python standard library only; no requirements file.

## Limits

- The Go and Rust stages were not run on the build machine; they run in CI only.
- The 940 and 945 writers produce only the segments the flow needs; they are not a general X12 writer.
- One order per pallet (no consolidation); the oversize item is a planned short ship.
- The receiver is a test double, not an ERP. There is no real carrier, partner, or network.

## Repositories

- [x12-edi-validator](https://github.com/andrew-myers-collab/x12-edi-validator)
- [pallet-wave-estimator](https://github.com/andrew-myers-collab/pallet-wave-estimator)
- [gs1-toolkit-rs](https://github.com/andrew-myers-collab/gs1-toolkit-rs)
- [event-relay-go](https://github.com/andrew-myers-collab/event-relay-go)

References: GS1 General Specifications, Release 26.0 (January 2026) for SSCC (AI 00), AI 02 with
AI 37, and AI 400. ASC X12 940, 945 and 997 in the 004010 layout that x12val reads.

## Data

All data is synthetic. Customers ("Acme Distribution", "Umbrella Labs", "Vandelay Imports"),
items (`DEMO-SKU-A` to `H`), orders, carriers and warehouses are invented. GTINs and SSCCs use the
GS1 restricted-circulation prefix `02`, which is not assigned to any company.

## License

MIT. See `LICENSE`.
