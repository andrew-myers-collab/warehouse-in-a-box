# Architecture

```mermaid
flowchart LR
    O[orders<br/>synthetic generator] -- "X12 940 files" --> V[x12-edi-validator<br/>x12val.validate]
    V -- "997 AK9*R for held orders" --> H[(held orders)]
    V -- "accepted 940s" --> P[pick list<br/>wave/pick-list.csv]
    P -- "CSV, node adapters/pallet_plan.js" --> W[pallet-wave-estimator<br/>stacking.estimate]
    W -- "plan.json (pallets, unplacedLines)" --> G[gs1-toolkit-rs<br/>gs1 sscc / build / barcode / validate]
    W -- "plan.json (placed cases)" --> E[945 writer<br/>checked by x12val]
    G -- "labels.json (SSCC per pallet)" --> R
    E -- "945 files" --> R[event-relay-go<br/>POST /events]
    R -- "HTTP POST + Idempotency-Key" --> X[Python receiver<br/>503, 503, then 200]
```

Each stage writes its own folder under `--out` and reads only files from earlier stage folders.

## orders -> x12-edi-validator

The `orders` stage draws N orders from a seeded random generator. Each order has 2 to 5 lines of
items from `data/items.csv`. A small writer in `wib/edi.py` writes one 940 per order. Order 3 gets
a planted defect: its W76 total is one higher than the sum of its W01 quantities. The `edi-in` stage
imports `x12val` from the sibling folder and calls `validate([(name, text)])` once per file. A file
with an error is held, and `x12val.ack.build_997` writes its 997. The held order does not go on.

## x12-edi-validator -> pick list

The `wave` stage reads the accepted order list from `edi-in/result.json` and the W01 lines of those
940 files. It joins each line to the item master and writes `wave/pick-list.csv` with the exact
pallet-wave-estimator header `order,item,qty,length_cm,width_cm,height_cm,weight_kg`. Check
XCHK001 compares the 940 case total with the pick-list case total.

## pick list -> pallet-wave-estimator

`node adapters/pallet_plan.js wave/pick-list.csv` loads `estimator.js`, `stacking.js` and `units.js`
from the sibling folder. It calls the layer model with the metric default settings and one order
per pallet (`consolidate: false`). It prints the pallets (id, orders, cases, layers) and the lines
that do not fit a pallet. XCHK001 also checks that placed plus unplaced cases equal the pick list.

## pallet-wave-estimator -> gs1-toolkit-rs

The `labels` stage builds the Rust CLI once with `cargo build --release`. For each pallet it asks
`gs1 sscc` for an SSCC, then `gs1 build` for the label string `00=<sscc> 400=<order>`. A pallet of
one item also gets `02=<gtin> 37=<cases>`. `gs1 barcode` draws one SVG per pallet and `gs1 validate`
checks all label strings. XCHK002 counts labels and SSCC repeats; XCHK003 compares label case
counts with placed cases.

## pallet-wave-estimator -> 945

The `edi-out` stage writes one 945 per accepted order. W12 ordered is the 940 quantity, shipped is
the placed cases, and the difference is the unplaced cases. x12val must find nothing in each 945.
XCHK004 compares the 945 files with the pallet plan.

## 945 -> event-relay-go -> receiver

The `notify` stage builds the relay once with `go build`, starts it on a free 127.0.0.1 port, and
starts a Python receiver on another free port. The receiver answers 503 to the first two requests,
so the relay must retry. One `shipment.shipped` event per 945 goes to `POST /events`. The stage
waits until the receiver holds every event ID, reads `/metrics`, then stops the relay. XCHK005
compares event lines with the 945 files; XCHK006 looks for a duplicate 2xx delivery.
