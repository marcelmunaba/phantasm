"""Score a scanner version against the hand labels: precision per rule, overall and per stratum.

Two views, both from the same labels (see notes/labeling-guide.md):
  call sites   one judgment per row of the label file (a line of code many tools reach counts once)
  findings     one per (server, rule, tool) as the scanner reports them: true when any of its
               evidence lines is labeled true, false when all are labeled false, open otherwise
R5 is labeled per server. Its verdict is also checked against the site labels: R5 should be
true only if the server has a true R2, a true R3 and a true R4 site.

Precision is true / (true + false); unsure and unlabeled rows are counted, not scored. The
interval is a 95% Wilson score interval.

    python corpus/score_labels.py                      # labels for the version in scratch/results/
    python corpus/score_labels.py scratch/labels/labels-v0.0.2.csv
"""

from __future__ import annotations

import csv
import glob
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_labels import LABELS, RESULTS, ROOT, VERDICTS, label_id  # noqa: E402

RULES = ("R1", "R2", "R3", "R4", "R5")
STRATA = ("10-30", "31-100", "101-500", "500+")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


class Tally:
    def __init__(self) -> None:
        self.n = defaultdict(int)  # "true" / "false" / "unsure" / "open"

    def add(self, verdict: str) -> None:
        self.n[verdict or "open"] += 1

    def cells(self) -> list[str]:
        t, f = self.n["true"], self.n["false"]
        if t + f:
            lo, hi = wilson(t, t + f)
            precision = f"{t / (t + f):.0%} ({lo:.0%}-{hi:.0%})"
        else:
            precision = "-"
        total = sum(self.n.values())
        return [str(total), str(t), str(f), str(self.n["unsure"]), str(self.n["open"]), precision]


def table(title: str, tallies: dict[str, Tally], keys) -> str:
    head = ["", "items", "true", "false", "unsure", "open", "precision (95% CI)"]
    lines = [f"### {title}", "", "| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
    for key in keys:
        if key in tallies:
            lines.append("| " + " | ".join([key, *tallies[key].cells()]) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    reports = [json.loads(Path(p).read_text()) for p in sorted(glob.glob(str(RESULTS / "[0-9]*.json")))]
    reports = [r for r in reports if "crash" not in r]
    versions = {r["scanner_version"] for r in reports}
    if len(versions) != 1:
        print(f"need reports from exactly one scanner version, found {sorted(versions)}", file=sys.stderr)
        return 2
    version = versions.pop()
    path = Path(argv[0]) if argv else LABELS / f"labels-v{version}.csv"
    if not path.exists():
        print(f"{path}: not found; run corpus/make_labels.py first", file=sys.stderr)
        return 2
    if f"v{version}" not in path.name:
        print(f"warning: {path.name} may not match the reports (scanner {version})", file=sys.stderr)

    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["status"] != "stale"]
    bad = [r["label_id"] for r in rows if r["verdict"].strip().lower() not in VERDICTS]
    if bad:
        print(f"invalid verdicts (use true, false, unsure or leave empty): {', '.join(bad[:10])}", file=sys.stderr)
        return 2
    verdict = {r["label_id"]: r["verdict"].strip().lower() for r in rows}

    # --- call sites -----------------------------------------------------------------
    site_rule, site_stratum = defaultdict(Tally), defaultdict(Tally)
    true_sites = defaultdict(set)  # server -> rules with a true site
    for r in rows:
        site_rule[r["rule"]].add(verdict[r["label_id"]])
        site_stratum[f"{r['rule']} {r['stratum']}"].add(verdict[r["label_id"]])
        if verdict[r["label_id"]] == "true":
            true_sites[int(r["label_id"][:2])].add(r["rule"])

    # --- findings, as reported per tool ---------------------------------------------------
    finding_rule = defaultdict(Tally)
    missing = 0
    for rep in reports:
        sid = rep["corpus"]["id"]
        for f in rep.get("findings", []):
            if f["rule"] == "R5":
                ids = [label_id(sid, "R5")]
            else:
                evs = f["evidence"][:1] if f["rule"] == "R1" else f["evidence"]
                ids = [label_id(sid, f["rule"], e["file"], e["line"]) for e in evs]
            vs = [verdict.get(i) for i in ids]
            missing += sum(v is None for v in vs)
            if "true" in vs:
                finding_rule[f["rule"]].add("true")
            elif vs and all(v == "false" for v in vs):
                finding_rule[f["rule"]].add("false")
            elif "unsure" in vs:
                finding_rule[f["rule"]].add("unsure")
            else:
                finding_rule[f["rule"]].add("")

    print(f"# Precision of phantasm {version} ({path.relative_to(ROOT) if path.is_relative_to(ROOT) else path})\n")
    print(table("Per call site", site_rule, RULES))
    print(table("Per finding (as reported, one per tool)", finding_rule, RULES))
    print(table("Per call site, by stratum", site_stratum, [f"{r} {s}" for r in RULES for s in STRATA]))

    # --- consistency -------------------------------------------------------------------
    notes = []
    if missing:
        notes.append(f"{missing} evidence lines have no row in the label file: rerun corpus/make_labels.py")
    for r in rows:
        if r["rule"] != "R5" or not verdict[r["label_id"]]:
            continue
        sid = int(r["label_id"][:2])
        holds = {"R2", "R3", "R4"} <= true_sites[sid]
        if verdict[r["label_id"]] == "true" and not holds:
            lacking = sorted({"R2", "R3", "R4"} - true_sites[sid])
            notes.append(f"server {sid:02d}: R5 labeled true but no true site for {', '.join(lacking)}")
        if verdict[r["label_id"]] == "false" and holds:
            notes.append(f"server {sid:02d}: R5 labeled false although R2, R3 and R4 all have true sites")
    if notes:
        print("### Checks\n")
        print("\n".join(f"- {n}" for n in notes))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
