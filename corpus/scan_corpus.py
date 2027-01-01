"""Scan every cloned corpus server and write one JSON report each, plus a summary table.

Reports go to scratch/results/ (git-ignored): they name servers next to their findings, which
are not published before maintainers have been contacted (see corpus/SAMPLING.md, "Use of the repositories").

    python corpus/scan_corpus.py
"""

from __future__ import annotations

import csv
import json
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phantasm import __version__  # noqa: E402
from phantasm.cli import scan  # noqa: E402

CLONES = ROOT / "scratch" / "corpus"
RESULTS = ROOT / "scratch" / "results"


WORKERS = 4


def scan_one(job: tuple[int, dict]) -> dict:
    """Scan one server, write its report and return its summary row."""
    i, row = job
    target = CLONES / row["full_name"].replace("/", "__")
    if row["subdir"]:
        target = target / row["subdir"]
    out = {"id": i, "stratum": row["stratum"], "full_name": row["full_name"],
           "commit": row["commit"], "subdir": row["subdir"]}
    start = time.perf_counter()
    try:
        report = scan(target)
        data = report.to_dict()
        rules = Counter(f.rule for f in report.findings)
        out.update(tools=len(report.tools), errors="; ".join(report.errors)[:200],
                   R1=rules["R1"], R2=rules["R2"], R3=rules["R3"], R4=rules["R4"],
                   R5=int("R5" in report.rules_fired), crash="")
        if data["commit"] != row["commit"]:
            out["errors"] = f"commit mismatch: scanned {data['commit']}; " + out["errors"]
    except Exception as exc:  # a crash is a result too: record it and go on
        data = {"crash": traceback.format_exc()}
        out.update(tools=0, errors="", R1=0, R2=0, R3=0, R4=0, R5=0,
                   crash=f"{type(exc).__name__}: {exc}"[:200])
    out["seconds"] = round(time.perf_counter() - start, 2)
    data["corpus"] = {k: out[k] for k in ("id", "stratum", "full_name", "commit", "subdir")}
    data["scanner_version"] = __version__
    (RESULTS / f"{i:02d}_{row['full_name'].replace('/', '__')}.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False))
    return out


def main() -> int:
    RESULTS.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(ROOT / "corpus" / "corpus.csv")))
    summary = []
    with ProcessPoolExecutor(WORKERS) as pool:
        for out in pool.map(scan_one, enumerate(rows, 1)):
            summary.append(out)
            status = out["crash"] or f"{out['tools']} tools, R1={out['R1']} R2={out['R2']} " \
                     f"R3={out['R3']} R4={out['R4']} R5={out['R5']} {out['errors'][:60]}"
            print(f"{out['id']:>2} {out['full_name']}: {status} ({out['seconds']}s)", flush=True)

    with open(RESULTS / "summary.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0]))
        w.writeheader()
        w.writerows(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
