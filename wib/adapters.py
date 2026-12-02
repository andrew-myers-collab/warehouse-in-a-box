"""Parse the stdout of the sibling tools. Each parser raises ValueError when the text does not parse."""
import json
import re

SSCC_RE = re.compile(r"^\d{18}$")
VALIDATE_RE = re.compile(r"^line\s+(\d+)\s+(OK|INVALID)\s+(.*)$")
SUMMARY_RE = re.compile(r"^Summary: (\d+) lines, (\d+) valid, (\d+) invalid$")
HRI_RE = re.compile(r"\((\d{2,4})\)([^(]*)")
METRIC_RE = re.compile(r"^([a-zA-Z_:][\w:]*(?:\{[^}]*\})?)\s+(\S+)$")


def parse_sscc(text):
    """`gs1 sscc` output: one SSCC-18 per line."""
    codes = [line.strip() for line in text.splitlines() if line.strip()]
    if not codes or not all(SSCC_RE.match(c) for c in codes):
        raise ValueError(f"gs1 sscc output does not parse: {text!r}")
    return codes


def parse_build(text):
    """`gs1 build` output: HRI, Raw and Scan lines."""
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("HRI", "Raw", "Scan"):
            out[key.strip().lower()] = value.strip()
    if "hri" not in out or "raw" not in out:
        raise ValueError(f"gs1 build output does not parse: {text!r}")
    return out


def parse_validate(text):
    """`gs1 validate` text output: one status line per data line, problem lines, then a summary."""
    lines, summary = [], None
    for raw in text.splitlines():
        m = VALIDATE_RE.match(raw.strip())
        if m:
            lines.append({"line": int(m[1]), "valid": m[2] == "OK", "input": m[3].strip(), "problems": []})
            continue
        s = raw.strip()
        if s.startswith(("ERROR:", "RULE:")) and lines:
            lines[-1]["problems"].append(s)
        m = SUMMARY_RE.match(s)
        if m:
            summary = {"lines": int(m[1]), "valid": int(m[2]), "invalid": int(m[3])}
    if summary is None or summary["lines"] != len(lines):
        raise ValueError(f"gs1 validate output does not parse: {text!r}")
    return {"lines": lines, "summary": summary}


def parse_hri(hri):
    """Split a bracket-form element string into [(ai, value)]."""
    return HRI_RE.findall(hri)


def parse_plan(text):
    """adapters/pallet_plan.js output: {pallets: [...], unplacedLines: [...]}."""
    try:
        plan = json.loads(text)
        for p in plan["pallets"]:
            if not (p["id"] and p["orders"] and isinstance(p["cases"], int)):
                raise ValueError("bad pallet")
            for layer in p["layers"]:
                layer["order"], layer["item"], int(layer["cases"])
        for u in plan["unplacedLines"]:
            u["order"], u["item"], int(u["cases"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"pallet plan output does not parse: {exc}") from exc
    return plan


def parse_metrics(text):
    """Prometheus text format: {series name with labels: float}. Comment lines are skipped."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = METRIC_RE.match(line)
        if not m:
            raise ValueError(f"metrics line does not parse: {line!r}")
        out[m[1]] = float(m[2])
    if not out:
        raise ValueError("metrics output is empty")
    return out
