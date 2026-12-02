"""Synthetic order generator, 940 and 945 writers, and a small segment reader."""
import csv
import random

CUSTOMERS = ("Acme Distribution", "Umbrella Labs", "Vandelay Imports")
CARRIERS = ("DEMO-CARRIER-A", "DEMO-CARRIER-B")
PICK_HEADER = ["order", "item", "qty", "length_cm", "width_cm", "height_cm", "weight_kg"]
OVERSIZE_ITEM = "DEMO-SKU-H"   # too large for a pallet: a short ship on purpose
HELD_INDEX = 2                 # order 3 gets the planted W76 defect
DOC_DATE, SHIP_DATE = "20261201", "20261202"


def read_items(path):
    """Return {item: row dict} from data/items.csv."""
    with open(path, newline="", encoding="utf-8") as fh:
        return {row["item"]: row for row in csv.DictReader(fh)}


def generate(n, seed, items):
    """Return n orders: [{order, customer, lines: [{item, qty}], defect}]."""
    rng = random.Random(seed)
    normal = sorted(i for i in items if i != OVERSIZE_ITEM)
    orders = []
    for k in range(n):
        picks = rng.sample(normal, rng.randint(2, 5))
        if k == 0:
            picks[-1] = OVERSIZE_ITEM
        orders.append({
            "order": f"DEMO-ORD-{1001 + k}",
            "customer": rng.choice(CUSTOMERS),
            "lines": [{"item": i, "qty": rng.randint(4, 40)} for i in picks],
            "defect": k == HELD_INDEX,
        })
    return orders


def envelope(set_id, func, control, body):
    """Wrap transaction set body segments in ISA/GS/ST and return the X12 text."""
    segs = [["ST", set_id, "0001"]] + body
    segs.append(["SE", str(len(segs) + 1), "0001"])
    isa = ["ISA", "00", " " * 10, "00", " " * 10, "ZZ", "WIBDEMOSENDER".ljust(15), "ZZ",
           "WIBDEMOWH".ljust(15), DOC_DATE[2:], "0800", "U", "00401", f"{control:09d}", "0", "T", ">"]
    gs = ["GS", func, "WIBDEMOSENDER", "WIBDEMOWH", DOC_DATE, "0800", str(control), "X", "004010"]
    tail = [["GE", "1", str(control)], ["IEA", "1", f"{control:09d}"]]
    return "".join("*".join(s) + "~\n" for s in [isa, gs] + segs + tail)


def write_940(order, control):
    """Return the 940 text for one order. A defect order has W76 one higher than the W01 sum."""
    body = [["W05", "N", order["order"], "PO-" + order["order"]],
            ["N1", "ST", order["customer"], "92", "DEMO-ST-01"],
            ["G62", "10", SHIP_DATE]]
    for n, line in enumerate(order["lines"], 1):
        body += [["LX", str(n)], ["W01", str(line["qty"]), "CS", "", "VN", line["item"]]]
    total = sum(line["qty"] for line in order["lines"]) + (1 if order.get("defect") else 0)
    body.append(["W76", str(total)])
    return envelope("940", "OW", control, body)


def write_945(order, customer, carrier, lines, weight_kg, control):
    """Return the 945 text. lines: [{item, ordered, shipped}]; difference = ordered - shipped."""
    body = [["W06", "F", order, SHIP_DATE, "SHIP-" + order],
            ["N1", "ST", customer, "92", "DEMO-ST-01"],
            ["G62", "11", SHIP_DATE],
            ["W27", "M", carrier]]
    for n, line in enumerate(lines, 1):
        diff = line["ordered"] - line["shipped"]
        status = "CC" if diff == 0 else "CP"
        body += [["LX", str(n)], ["W12", status, str(line["ordered"]), str(line["shipped"]), str(diff),
                                  "CS", "", "VN", line["item"]]]
    body.append(["W03", str(sum(line["shipped"] for line in lines)), f"{weight_kg:.1f}", "KG"])
    return envelope("945", "SW", control, body)


def segments(text):
    """Split X12 text (terminator ~, separator *) into lists of elements."""
    return [s.strip().split("*") for s in text.split("~") if s.strip()]


def read_940(text):
    """Return (order, customer, [(item, qty)]) from 940 text."""
    segs = segments(text)
    order = next(s[2] for s in segs if s[0] == "W05")
    customer = next((s[2] for s in segs if s[0] == "N1"), "")
    return order, customer, [(s[5], int(s[1])) for s in segs if s[0] == "W01"]


def read_945(text):
    """Return {order, customer, carrier, lines: {item: {ordered, shipped, diff}}} from 945 text."""
    segs = segments(text)
    lines = {s[8]: {"ordered": int(s[2]), "shipped": int(s[3]), "diff": int(s[4])}
             for s in segs if s[0] == "W12"}
    return {"order": next(s[2] for s in segs if s[0] == "W06"),
            "customer": next((s[2] for s in segs if s[0] == "N1"), ""),
            "carrier": next((s[2] for s in segs if s[0] == "W27"), ""),
            "lines": lines}


def pick_rows(accepted_940s, items):
    """Return pick-list rows (PICK_HEADER order), one per W01 line of the accepted 940 texts."""
    rows = []
    for text in accepted_940s:
        order, _, lines = read_940(text)
        for item, qty in lines:
            it = items[item]
            rows.append([order, item, qty, it["length_cm"], it["width_cm"], it["height_cm"], it["weight_kg"]])
    return rows


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
