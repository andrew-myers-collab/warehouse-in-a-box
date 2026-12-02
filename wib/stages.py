"""The six stages. Each stage reads files from earlier stage folders, calls a sibling tool through
its public interface, writes its own folder, and adds its keys to ctx.res (see rules.py)."""
import csv
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import adapters, edi, rules
from .receiver import Receiver

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT = 120          # seconds per stage command (STG001)
WAIT = 30              # seconds to wait for the relay and the receiver
EXE = ".exe" if os.name == "nt" else ""
SSCC_PREFIX = "0200000"


class StageError(Exception):
    """A stage command failed, timed out, or printed output that does not parse (STG001)."""


class Ctx:
    def __init__(self, repos, out, n, seed, tools, x12val):
        self.repos, self.out, self.n, self.seed = Path(repos), Path(out), n, seed
        self.tools, self.x12val = tools, x12val
        self.items = edi.read_items(ROOT / "data" / "items.csv")
        self.res = {"failed": []}

    def path(self, stage):
        return self.out / stage

    def dir(self, stage):
        p = self.out / stage
        p.mkdir(parents=True, exist_ok=True)
        return p

    def repo(self, name):
        return self.repos / name


def call(cmd, cwd=None, env=None, ok=(0,)):
    """Run one command with the stage time limit. Return stdout. Raise StageError on failure."""
    name = " ".join([Path(str(cmd[0])).name] + [str(c) for c in cmd[1:3]])
    try:
        p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise StageError(f"`{name}` timed out after {TIMEOUT} s") from None
    except OSError as exc:
        raise StageError(f"`{name}` did not start: {exc}") from None
    if p.returncode not in ok:
        tail = (p.stderr.strip() or p.stdout.strip()).splitlines()[-1:] or [""]
        raise StageError(f"`{name}` exited {p.returncode}: {tail[0]}")
    return p.stdout


def write(path, text):
    Path(path).write_bytes(text.encode("utf-8"))  # keep LF line ends on every OS


def read(path):
    return Path(path).read_text(encoding="utf-8")


def stage_orders(ctx):
    d = ctx.dir("orders")
    orders = edi.generate(ctx.n, ctx.seed, ctx.items)
    edi.write_csv(d / "orders.csv", ["order", "item", "qty"],
                  [[o["order"], line["item"], line["qty"]] for o in orders for line in o["lines"]])
    for k, o in enumerate(orders, 1):
        write(d / f"{o['order']}.940", edi.write_940(o, 100 + k))
    lines = sum(len(o["lines"]) for o in orders)
    counts = {"orders": len(orders), "lines": lines, "files_940": len(orders)}
    return counts, f"{len(orders)} orders, {lines} lines, 940 files: {len(orders)}"


def stage_edi_in(ctx):
    x12, d = ctx.x12val, ctx.dir("edi-in")
    accepted, held, ak9 = {}, {}, set()
    for n, path in enumerate(sorted(ctx.path("orders").glob("*.940")), 1):
        text = read(path)
        order, _, lines = edi.read_940(text)
        errors = sorted({f.rule for f in x12.validate([(path.name, text)]) if f.severity == "error"})
        if errors:
            ack, statuses = x12.ack.build_997(path.name, text, control=n)
            write(d / f"{order}.997", ack)
            held[order] = errors
            ak9.update(statuses)
        else:
            qty = Counter()
            for item, q in lines:
                qty[item] += q
            accepted[order] = dict(qty)
    required = list(x12.validator.SET_SPECS["940"]["required"])
    write(d / "result.json", json.dumps({"accepted": accepted, "held": held, "required_940": required}, indent=2))
    ctx.res["accepted"], ctx.res["held"] = accepted, held
    summary = f"{len(accepted)} accepted, {len(held)} held"
    if held:
        detail = ", ".join(f"{o}: {'/'.join(r)}" for o, r in held.items())
        summary += f" ({detail}) -> 997 AK9*{'/'.join(sorted(ak9))}"
    return {"accepted": len(accepted), "held": len(held), "acks_997": len(held)}, summary


def stage_wave(ctx):
    d = ctx.dir("wave")
    accepted = json.loads(read(ctx.path("edi-in") / "result.json"))["accepted"]
    texts = [read(ctx.path("orders") / f"{o}.940") for o in sorted(accepted)]
    edi.write_csv(d / "pick-list.csv", edi.PICK_HEADER, edi.pick_rows(texts, ctx.items))
    env = dict(os.environ, WIB_REPOS=str(ctx.repos))
    out = call([ctx.tools["node"], ROOT / "adapters" / "pallet_plan.js", d / "pick-list.csv"], env=env)
    plan = adapters.parse_plan(out)
    write(d / "plan.json", json.dumps(plan, indent=2))
    pick = [(r["order"], r["item"], int(r["qty"])) for r in _csv_rows(d / "pick-list.csv")]
    ctx.res["pick"], ctx.res["plan"] = pick, plan
    u = len(plan["unplacedLines"])
    counts = {"pick_lines": len(pick), "pallets": len(plan["pallets"]), "unplaced_lines": u,
              "placed_cases": sum(p["cases"] for p in plan["pallets"])}
    return counts, f"pick list {len(pick)} lines, {len(plan['pallets'])} pallets, {u} unplaced line{'' if u == 1 else 's'}"


def _csv_rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def stage_labels(ctx):
    d, repo = ctx.dir("labels"), ctx.repo("gs1-toolkit-rs")
    call([ctx.tools["cargo"], "build", "--release", "--quiet"], cwd=repo)
    gs1 = repo / "target" / "release" / f"gs1{EXE}"
    plan = json.loads(read(ctx.path("wave") / "plan.json"))
    labels = []
    for n, p in enumerate(plan["pallets"], 1):
        sscc = adapters.parse_sscc(call([gs1, "sscc", "--prefix", SSCC_PREFIX, "--serial", n]))[0]
        pairs = [f"00={sscc}", f"400={p['orders'][0]}"]
        items = {layer["item"] for layer in p["layers"]}
        if len(items) == 1:
            pairs += [f"02={ctx.items[items.pop()]['gtin14']}", f"37={p['cases']}"]
        built = adapters.parse_build(call([gs1, "build", *pairs]))
        call([gs1, "barcode", "--out", d / f"{p['id']}.svg", *pairs])
        labels.append({"pallet": p["id"], "order": p["orders"][0], "sscc": sscc,
                       "hri": built["hri"], "raw": built["raw"]})
    write(d / "labels.txt", "".join(lab["hri"] + "\n" for lab in labels))
    report = adapters.parse_validate(call([gs1, "validate", d / "labels.txt"], ok=(0, 1)))
    for lab, line in zip(labels, report["lines"]):
        lab["valid"] = line["valid"]
    write(d / "labels.json", json.dumps(labels, indent=2))
    ctx.res["labels"] = labels
    bad = report["summary"]["invalid"]
    if bad or report["summary"]["lines"] != len(labels):
        raise StageError(f"gs1 validate: {bad} of {len(labels)} labels invalid")
    return {"labels": len(labels), "valid": report["summary"]["valid"]}, f"{len(labels)} SSCC labels, all valid"


def stage_edi_out(ctx):
    x12, d = ctx.x12val, ctx.dir("edi-out")
    plan = json.loads(read(ctx.path("wave") / "plan.json"))
    placed = rules.placed_by(plan)
    accepted = sorted(json.loads(read(ctx.path("edi-in") / "result.json"))["accepted"])
    e945, findings = {}, []
    for k, order in enumerate(accepted, 1):
        _, customer, lines = edi.read_940(read(ctx.path("orders") / f"{order}.940"))
        rows = [{"item": i, "ordered": q, "shipped": placed[(order, i)]} for i, q in lines]
        weight = sum(r["shipped"] * float(ctx.items[r["item"]]["weight_kg"]) for r in rows)
        carrier = edi.CARRIERS[k % len(edi.CARRIERS)]
        path = d / f"{order}.945"
        write(path, edi.write_945(order, customer, carrier, rows, weight, 500 + k))
        text = read(path)
        findings += x12.validate([(path.name, text)])
        e945[order] = edi.read_945(text)["lines"]
    ctx.res["e945"] = e945
    write(d / "findings.json", json.dumps([f.__dict__ for f in findings], indent=2))
    if findings:
        raise StageError(f"x12val found {len(findings)} finding(s) in the 945 files: {findings[0].message}")
    return {"files_945": len(e945), "findings": 0}, f"{len(e945)} x 945, 0 findings"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(method, url, body=None, headers=None):
    """Return (status, text). Status 0 means no connection."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except OSError:
        return 0, ""


def wait_until(test, message):
    end = time.monotonic() + WAIT
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.1)
    raise StageError(message)


def build_events(ctx):
    labels_file = ctx.path("labels") / "labels.json"
    labels = json.loads(read(labels_file)) if labels_file.exists() else []
    events = []
    for path in sorted(ctx.path("edi-out").glob("*.945")):
        info = edi.read_945(read(path))
        events.append({
            "event_id": "DEMO-SHP-" + info["order"].rsplit("-", 1)[-1], "event_type": "shipment.shipped",
            "warehouse": "WH-DEMO-01", "customer": info["customer"], "carrier": info["carrier"],
            "lines": [{"sku": i, "qty": v["shipped"]} for i, v in info["lines"].items() if v["shipped"]],
            "sscc": [lab["sscc"] for lab in labels if lab["order"] == info["order"]],
        })
    return events


def stage_notify(ctx):
    d, repo = ctx.dir("notify"), ctx.repo("event-relay-go")
    events = build_events(ctx)
    write(d / "events.json", json.dumps(events, indent=2))
    tmp = Path(tempfile.mkdtemp(prefix="wib-relay-"))
    try:
        relay = tmp / f"relay{EXE}"
        call([ctx.tools["go"], "build", "-o", relay, "./cmd/relay"], cwd=repo)
        with Receiver(fail_first=2) as rcv, open(d / "relay.log", "w", encoding="utf-8") as log:
            port = free_port()
            proc = subprocess.Popen([str(relay), "-addr", f"127.0.0.1:{port}", "-data", str(tmp / "data"),
                                     "-target", f"erp=http://127.0.0.1:{rcv.port}/in",
                                     "-base-backoff", "50ms", "-max-attempts", "5"],
                                    stdout=log, stderr=subprocess.STDOUT)
            try:
                base = f"http://127.0.0.1:{port}"
                wait_until(lambda: http("GET", base + "/healthz")[0] == 200, "relay /healthz did not answer 200")
                for ev in events:
                    status, text = http("POST", base + "/events", json.dumps(ev).encode(),
                                        {"Content-Type": "application/json", "Idempotency-Key": ev["event_id"]})
                    if status != 202:
                        raise StageError(f"POST /events {ev['event_id']} answered {status}: {text.strip()}")
                ids = {ev["event_id"] for ev in events}
                wait_until(lambda: ids <= rcv.delivered(), f"receiver did not get every event in {WAIT} s")
                status, metrics_text = http("GET", base + "/metrics")
            finally:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            received = rcv.snapshot()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    write(d / "received.json", json.dumps(received, indent=2))
    write(d / "metrics.txt", metrics_text)
    ctx.res["events"], ctx.res["received"] = events, received
    m = adapters.parse_metrics(metrics_text)
    retries, dead = int(m["relay_delivery_retries_total"]), int(m["relay_dead_lettered_total"])
    counts = {"events": len(events), "requests": len(received), "retries": retries, "dead_letters": dead}
    return counts, f"{len(events)} events, {retries} retries, {dead} dead letters"


@dataclass
class Stage:
    name: str
    tool: str          # toolchain the stage needs, or "" for Python only
    after: tuple       # stages that must pass first
    fn: object
    inputs: str
    outputs: str


STAGES = [
    Stage("orders", "", (), stage_orders, "data/items.csv, --orders, --seed", "orders/orders.csv, orders/*.940"),
    Stage("edi-in", "", ("orders",), stage_edi_in, "orders/*.940 -> x12val.validate",
          "edi-in/result.json, edi-in/*.997"),
    Stage("wave", "node", ("edi-in",), stage_wave, "edi-in/result.json, orders/*.940",
          "wave/pick-list.csv, wave/plan.json (pallet-wave-estimator)"),
    Stage("labels", "cargo", ("wave",), stage_labels, "wave/plan.json -> gs1 sscc/build/barcode/validate",
          "labels/labels.json, labels/labels.txt, labels/*.svg"),
    Stage("edi-out", "", ("wave",), stage_edi_out, "wave/plan.json, accepted orders/*.940",
          "edi-out/*.945 (validated by x12val)"),
    Stage("notify", "go", ("edi-out",), stage_notify, "edi-out/*.945, labels/labels.json",
          "notify/events.json, received.json, metrics.txt (event-relay-go)"),
]
