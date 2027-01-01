"""Build the label file for one scanner version from the corpus reports in scratch/results/.

One row per thing to judge, so a line of code that many tools reach is judged once:
  R2 / R3 / R4   one row per (server, rule, evidence line), listing the tools that reach it
  R1             one row per (server, description finding)
  R5             one row per server where it fired

The file goes to scratch/labels/ (git-ignored): it names servers next to their findings (see
corpus/SAMPLING.md, "Use of the repositories"). Rerunning keeps every verdict and comment already entered, so it
is safe to regenerate. Rows whose finding disappeared are kept at the end, marked `stale`.

    python corpus/make_labels.py            # scratch/labels/labels-v<version>.csv
"""

from __future__ import annotations

import csv
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "scratch" / "results"
LABELS = ROOT / "scratch" / "labels"
COLUMNS = ["label_id", "server", "stratum", "rule", "why", "code", "open", "tools_count", "tools",
           "via", "verdict", "comment", "status"]
VERDICTS = {"", "true", "false", "unsure"}
RULE_ORDER = {"R1": 0, "R2": 1, "R3": 2, "R4": 3, "R5": 4}


def label_id(server: int, rule: str, file: str | None = None, line: int | None = None) -> str:
    return f"{server:02d}:{rule}" + (f":{file}:{line}" if file else "")


def description_excerpt(description: str, message: str, width: int = 200) -> str:
    """The part of a tool description around the phrase an R1 message quotes."""
    quoted = message.split(": ", 1)[-1].strip("'")
    try:
        phrase = quoted.encode("latin-1", "backslashreplace").decode("unicode_escape")
    except UnicodeDecodeError:
        phrase = quoted
    at = description.lower().find(phrase.lower()[:40])
    if at < 0:
        return " ".join(description.split())[: 2 * width]
    start, end = max(0, at - width), min(len(description), at + len(phrase) + width)
    text = " ".join(description[start:end].split())
    return ("..." if start else "") + text + ("..." if end < len(description) else "")


def rows_for(report: dict) -> list[dict]:
    meta = report["corpus"]
    sid, folder = meta["id"], meta["full_name"].replace("/", "__")
    base = Path("scratch/corpus") / folder / meta["subdir"] if meta["subdir"] else Path("scratch/corpus") / folder
    common = {"server": f"{sid:02d} {meta['full_name']}", "stratum": meta["stratum"]}
    descriptions = {t["name"]: t["description"] for t in report.get("tools", [])}
    sites: dict[str, dict] = {}
    for f in report.get("findings", []):
        rule = f["rule"]
        if rule == "R5":
            sites[label_id(sid, "R5")] = {**common, "rule": "R5", "why": f["message"], "code": "",
                                          "open": "", "tools": [], "via": []}
            continue
        for ev in f["evidence"][:1] if rule == "R1" else f["evidence"]:
            key = label_id(sid, rule, ev["file"], ev["line"])
            row = sites.setdefault(key, {**common, "rule": rule, "why": set(), "code": ev["code"].strip(),
                                         "open": f"{base / ev['file']}:{ev['line']}", "tools": [], "via": []})
            row["why"].add(f["message"] if rule == "R1" else ev["note"])
            if rule == "R1":
                row["code"] = description_excerpt(descriptions.get(f["tool"], ""), f["message"])
            if f["tool"] not in row["tools"]:
                row["tools"].append(f["tool"])
            if not row["via"] or len(ev["via"]) < len(row["via"]):
                row["via"] = ev["via"]  # the shortest chain is the easiest to check
    out = []
    for key, row in sites.items():
        why = row["why"] if isinstance(row["why"], str) else "; ".join(sorted(row["why"]))
        tools = sorted(row["tools"])
        out.append({"label_id": key, "server": row["server"], "stratum": row["stratum"],
                    "rule": row["rule"], "why": why, "code": row["code"][:600], "open": row["open"],
                    "tools_count": len(tools) or "", "tools": ", ".join(tools[:8]) + (" ..." if len(tools) > 8 else ""),
                    "via": " -> ".join(row["via"]), "verdict": "", "comment": "", "status": ""})
    return out


def main() -> int:
    reports = [json.loads(Path(p).read_text()) for p in sorted(glob.glob(str(RESULTS / "[0-9]*.json")))]
    reports = [r for r in reports if "crash" not in r]
    if not reports:
        print("no reports in scratch/results/: run corpus/scan_corpus.py first", file=sys.stderr)
        return 2
    versions = {r["scanner_version"] for r in reports}
    if len(versions) != 1:
        print(f"reports come from several scanner versions: {sorted(versions)}", file=sys.stderr)
        return 2
    version = versions.pop()
    LABELS.mkdir(parents=True, exist_ok=True)
    path = LABELS / f"labels-v{version}.csv"

    old = {}
    if path.exists():
        with open(path, newline="") as f:
            old = {r["label_id"]: r for r in csv.DictReader(f)}

    rows = [row for r in reports for row in rows_for(r)]
    rows.sort(key=lambda r: (RULE_ORDER[r["rule"]], r["label_id"]))
    current = {r["label_id"] for r in rows}
    for row in rows:
        if row["label_id"] in old:
            row["verdict"] = old[row["label_id"]]["verdict"]
            row["comment"] = old[row["label_id"]]["comment"]
    stale = [{**r, "status": "stale"} for k, r in old.items() if k not in current and (r["verdict"] or r["comment"])]

    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows + stale)

    by_rule = {}
    for r in rows:
        by_rule[r["rule"]] = by_rule.get(r["rule"], 0) + 1
    kept = sum(1 for r in rows if r["verdict"] or r["comment"])
    print(f"{path.relative_to(ROOT)}: {len(rows)} rows "
          f"({', '.join(f'{k} {v}' for k, v in sorted(by_rule.items()))}); "
          f"{kept} with labels kept, {len(stale)} stale")
    return 0


if __name__ == "__main__":
    sys.exit(main())
