"""Command line: run, doctor, stages."""
import argparse
import importlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import rules
from .stages import STAGES, Ctx, StageError

SIBLINGS = ("x12-edi-validator", "pallet-wave-estimator", "gs1-toolkit-rs", "event-relay-go")
TOOLS = ("python", "node", "go", "cargo")


def repos_dir():
    return Path(os.environ.get("WIB_REPOS", "..")).resolve()


def find_tools():
    """Return {tool: path or None}. Python is the running interpreter."""
    return {t: sys.executable if t == "python" else shutil.which(t) for t in TOOLS}


def load_x12val(repos):
    """Import x12val from the sibling repo. Return a namespace with validate, ack, validator."""
    path = str(Path(repos) / "x12-edi-validator")
    if path not in sys.path:
        sys.path.insert(0, path)
    x12 = importlib.import_module("x12val")
    importlib.import_module("x12val.ack")
    importlib.import_module("x12val.validator")
    return x12


def run_stages(ctx, out):
    """Run every stage. Return the list of stage report entries."""
    report = []
    status_of = {}
    for i, st in enumerate(STAGES, 1):
        entry = {"name": st.name, "status": "skipped", "seconds": 0.0, "counts": {}, "summary": ""}
        blocked = next((a for a in st.after if status_of.get(a) != "passed"), None)
        if st.tool and not ctx.tools.get(st.tool):
            entry["summary"] = f"{st.tool} not found"
        elif blocked:
            entry["summary"] = f"{blocked} {status_of[blocked]}"
        else:
            start = time.monotonic()
            try:
                entry["counts"], entry["summary"] = st.fn(ctx)
                entry["status"] = "passed"
            except (StageError, ValueError, OSError, KeyError) as exc:
                entry["status"] = "failed"
                entry["summary"] = f"STG001 {exc}"
                ctx.res["failed"].append((st.name, str(exc)))
            entry["seconds"] = round(time.monotonic() - start, 2)
        status_of[st.name] = entry["status"]
        report.append(entry)
        print(stage_line(i, entry), file=out, flush=True)
    return report


def stage_line(i, e):
    head = f"[{i}/{len(STAGES)}] {e['name']:<10} "
    if e["status"] == "skipped":
        return head + f"SKIPPED ({e['summary']})"
    word = "passed" if e["status"] == "passed" else "FAILED"
    return head + f"{word:<8}{e['summary']}"


def checks_line(checks):
    xchk = [c for c in checks if c["rule"].startswith("XCHK")]
    if all(c["status"] == rules.HELD for c in xchk):
        head = f"checks: {xchk[0]['rule']}..{xchk[-1]['rule']} held"
    else:
        parts = []
        for status in (rules.HELD, rules.FIRED, rules.SKIPPED):
            ids = [c["rule"] for c in xchk if c["status"] == status]
            if ids:
                parts.append(f"{len(ids)} {status} ({', '.join(ids)})")
        head = "checks: " + ", ".join(parts)
    fired = [f"  {c['rule']} fired: {c['message']}" for c in checks if c["status"] == rules.FIRED]
    return "\n".join([head] + fired)


def markdown(report):
    out = ["# Run report", "", "| Stage | Status | Seconds | Summary |", "|---|---|---|---|"]
    out += [f"| {s['name']} | {s['status']} | {s['seconds']} | {s['summary']} |" for s in report["stages"]]
    out += ["", "| Rule | Status | Message |", "|---|---|---|"]
    out += [f"| {c['rule']} | {c['status']} | {c['message']} |" for c in report["checks"]]
    return "\n".join(out) + "\n"


def cmd_run(args):
    repos = repos_dir()
    missing = [n for n in SIBLINGS if not (repos / n).is_dir()]
    if missing:
        print(f"error: sibling repo missing under {repos}: {', '.join(missing)} (set WIB_REPOS)", file=sys.stderr)
        return 2
    tools = find_tools()
    if args.require_all:
        absent = [f"{s.name} ({s.tool} not found)" for s in STAGES if s.tool and not tools.get(s.tool)]
        if absent:
            print(f"error: --require-all, but these stages would skip: {', '.join(absent)}", file=sys.stderr)
            return 2
    try:
        x12 = load_x12val(repos)
    except ImportError as exc:
        print(f"error: cannot import x12val from {repos / SIBLINGS[0]}: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    for st in STAGES:
        shutil.rmtree(out / st.name, ignore_errors=True)  # no stale files from an earlier run
    out.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(repos, out, args.orders, args.seed, tools, x12)
    text_out = sys.stdout if args.format == "text" else open(os.devnull, "w")
    try:
        stages = run_stages(ctx, text_out)
        checks = rules.check_all(ctx.res)
        report = {"stages": stages, "checks": checks}
        (out / "run-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (out / "run-report.md").write_text(markdown(report), encoding="utf-8")
        if args.format == "json":
            print(json.dumps(report, indent=2))
        else:
            print(checks_line(checks))
            print(f"report: {out / 'run-report.md'}")
    finally:
        if text_out is not sys.stdout:
            text_out.close()
    bad = any(s["status"] == "failed" for s in stages) or any(c["status"] == rules.FIRED for c in checks)
    if args.require_all and any(s["status"] == "skipped" for s in stages):
        return max(2, int(bad))
    return 1 if bad else 0


def cmd_doctor(_args):
    repos = repos_dir()
    print(f"siblings (WIB_REPOS -> {repos}):")
    missing = 0
    for name in SIBLINGS:
        found = (repos / name).is_dir()
        missing += not found
        print(f"  {name:<22} {'found' if found else 'missing':<8} {repos / name}")
    print("toolchains:")
    for tool, path in find_tools().items():
        print(f"  {tool:<8} {'found' if path else 'missing':<8} {path or ''}")
    return 2 if missing else 0


def cmd_stages(_args):
    for i, st in enumerate(STAGES, 1):
        print(f"[{i}/{len(STAGES)}] {st.name:<8} needs: {st.tool or 'python'}")
        print(f"      in:  {st.inputs}")
        print(f"      out: {st.outputs}")
    return 0


def positive(text):
    n = int(text)
    if not 1 <= n <= 500:
        raise argparse.ArgumentTypeError("must be 1 to 500")
    return n


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m wib", description="Order-to-ship flow across four tools.")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run all stages and the reconciliation checks")
    r.add_argument("--orders", type=positive, default=6)
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--out", default="out")
    r.add_argument("--require-all", action="store_true", help="exit 2 when a stage would be skipped")
    r.add_argument("--format", choices=("text", "json"), default="text")
    sub.add_parser("doctor", help="show sibling repos and toolchains")
    sub.add_parser("stages", help="list the stages with inputs and outputs")
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return exc.code
    return {"run": cmd_run, "doctor": cmd_doctor, "stages": cmd_stages}[args.cmd](args)
