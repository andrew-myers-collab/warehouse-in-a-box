"""Cross-stage reconciliation rules. Each rule reads the shared result dict and returns
(status, message) where status is held, fired, or skipped.

Result dict keys (a stage adds its keys only when it ran):
  failed    [(stage, message)]                       every stage
  held      {order: [rule IDs]}                      edi-in
  accepted  {order: {item: qty}} from accepted 940s  edi-in
  pick      [(order, item, qty)]                     wave
  plan      {pallets: [...], unplacedLines: [...]}   wave
  labels    [{pallet, order, sscc, hri, valid}]      labels
  e945      {order: {item: {ordered, shipped, diff}}} edi-out
  events    [event payload]                          notify
  received  [{key, status, body}]                    notify
"""
from collections import Counter, defaultdict

from .adapters import parse_hri

HELD, FIRED, SKIPPED = "held", "fired", "skipped"


def order_of(event):
    """Event DEMO-SHP-1001 belongs to order DEMO-ORD-1001."""
    return "DEMO-ORD-" + event["event_id"].rsplit("-", 1)[-1]


def need(res, *keys):
    missing = [k for k in keys if k not in res]
    return f"needs {', '.join(missing)} (stage did not run)" if missing else None


def placed_by(plan):
    """Return {(order, item): placed cases} from the pallet plan."""
    out = Counter()
    for p in plan["pallets"]:
        for layer in p["layers"]:
            out[(layer["order"], layer["item"])] += int(layer["cases"])
    return out


def unplaced_by(plan):
    out = Counter()
    for u in plan["unplacedLines"]:
        out[(u["order"], u["item"])] += int(u["cases"])
    return out


def per_order(counter):
    out = Counter()
    for (order, _), n in counter.items():
        out[order] += n
    return out


def xchk001(res):
    if (why := need(res, "accepted", "pick", "plan")):
        return SKIPPED, why
    in_940 = sum(q for lines in res["accepted"].values() for q in lines.values())
    picked = sum(q for _, _, q in res["pick"])
    placed = sum(placed_by(res["plan"]).values())
    unplaced = sum(unplaced_by(res["plan"]).values())
    if in_940 != picked:
        return FIRED, f"accepted 940s hold {in_940} cases; pick list holds {picked}"
    if picked != placed + unplaced:
        return FIRED, f"pick list holds {picked} cases; plan has {placed} placed + {unplaced} unplaced"
    return HELD, f"{in_940} cases = {placed} placed + {unplaced} unplaced"


def xchk002(res):
    if (why := need(res, "plan", "labels")):
        return SKIPPED, why
    pallets, labels = len(res["plan"]["pallets"]), len(res["labels"])
    if labels != pallets:
        return FIRED, f"{labels} SSCC labels for {pallets} pallets"
    repeats = [s for s, n in Counter(lab["sscc"] for lab in res["labels"]).items() if n > 1]
    if repeats:
        return FIRED, f"SSCC repeats: {', '.join(repeats)}"
    return HELD, f"{labels} unique SSCCs for {pallets} pallets"


def xchk003(res):
    if (why := need(res, "plan", "labels")):
        return SKIPPED, why
    pallets = {p["id"]: p for p in res["plan"]["pallets"]}
    counted = 0
    for lab in res["labels"]:
        counts = [int(v) for ai, v in parse_hri(lab["hri"]) if ai == "37"]
        if counts:
            counted += sum(counts)
        else:
            counted += int(pallets.get(lab["pallet"], {}).get("cases", 0))
    placed = sum(p["cases"] for p in pallets.values())
    if counted != placed:
        return FIRED, f"labels account for {counted} cases; plan placed {placed}"
    return HELD, f"labels account for all {placed} placed cases"


def xchk004(res):
    if (why := need(res, "plan", "e945")):
        return SKIPPED, why
    placed, unplaced = per_order(placed_by(res["plan"])), per_order(unplaced_by(res["plan"]))
    bad = []
    for order, lines in sorted(res["e945"].items()):
        shipped = sum(v["shipped"] for v in lines.values())
        diff = sum(v["diff"] for v in lines.values())
        if shipped != placed[order]:
            bad.append(f"{order}: W12 shipped {shipped} != placed {placed[order]}")
        if diff != unplaced[order]:
            bad.append(f"{order}: W12 difference {diff} != unplaced {unplaced[order]}")
    if bad:
        return FIRED, "; ".join(bad)
    return HELD, f"{len(res['e945'])} x 945 match the plan"


def xchk005(res):
    if (why := need(res, "e945", "events", "received")):
        return SKIPPED, why
    bad = []
    by_order = {o: {i: v["shipped"] for i, v in lines.items() if v["shipped"]} for o, lines in res["e945"].items()}
    for ev in res["events"]:
        qty = defaultdict(int)
        for line in ev.get("lines", []):
            qty[line["sku"]] += int(line["qty"])
        expected = by_order.get(order_of(ev))
        if expected is None or {k: v for k, v in qty.items() if v} != expected:
            bad.append(f"{ev['event_id']}: lines {dict(qty)} != 945 shipped {expected}")
    got = {r["key"] for r in res["received"] if 200 <= r["status"] < 300}
    bad += [f"{ev['event_id']} never reached the receiver" for ev in res["events"] if ev["event_id"] not in got]
    if bad:
        return FIRED, "; ".join(bad)
    return HELD, f"{len(res['events'])} events match their 945 and reached the receiver"


def xchk006(res):
    if (why := need(res, "received")):
        return SKIPPED, why
    ok = Counter(r["key"] for r in res["received"] if 200 <= r["status"] < 300)
    dups = sorted(k for k, n in ok.items() if n > 1)
    if dups:
        return FIRED, f"duplicate delivery: {', '.join(dups)}"
    return HELD, f"{len(ok)} keys, each delivered once"


def xchk007(res):
    if (why := need(res, "held")):
        return SKIPPED, why
    held = set(res["held"])
    seen = []
    if "pick" in res and held & {o for o, _, _ in res["pick"]}:
        seen.append("pick list")
    if "plan" in res and held & ({o for p in res["plan"]["pallets"] for o in p["orders"]}
                                 | {u["order"] for u in res["plan"]["unplacedLines"]}):
        seen.append("pallet plan")
    if "labels" in res and held & {lab["order"] for lab in res["labels"]}:
        seen.append("labels")
    if "e945" in res and held & set(res["e945"]):
        seen.append("945")
    if "events" in res and held & {order_of(ev) for ev in res["events"]}:
        seen.append("events")
    if seen:
        return FIRED, f"held order(s) {', '.join(sorted(held))} found in: {', '.join(seen)}"
    return HELD, f"{len(held)} held order(s) stay out of later stages"


def stg001(res):
    failed = res.get("failed", [])
    if failed:
        return FIRED, "; ".join(f"{stage}: {msg}" for stage, msg in failed)
    return HELD, "every stage that ran exited 0 and its output parsed"


RULES = [("XCHK001", xchk001), ("XCHK002", xchk002), ("XCHK003", xchk003), ("XCHK004", xchk004),
         ("XCHK005", xchk005), ("XCHK006", xchk006), ("XCHK007", xchk007), ("STG001", stg001)]


def check_all(res):
    out = []
    for rule, fn in RULES:
        status, message = fn(res)
        out.append({"rule": rule, "status": status, "message": message})
    return out
