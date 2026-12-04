#!/usr/bin/env python3
"""Tables for the real-app runs (docs/eval-results/app-<model>-score.json), one row per model.

Quality numbers come from the score files written by scripts/score_app_run.py. The minutes are the
job times the app stored for each run (read from its jobs collection when the run was made); they are
kept here because the score files list every job of the project, not only the run's own.

    python scripts/summarize_app_runs.py
"""
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1] / "docs" / "eval-results"
# model slug -> (display name, generation minutes, PR job minutes (5 jobs run together), Mind Map minutes, impact seconds)
RUNS = [
    ("qwen2.5-3b", "qwen2.5:3b", 27.0, "about 21 (wall clock)", 11.0, 35.5),
    ("qwen2.5-7b", "qwen2.5:7b", 30.2, "11 to 12", 16.3, 25.0),
    ("qwen3-4b-instruct-2507-q4_K_M", "qwen3:4b-instruct-2507", 29.1, "7.3 to 7.7", 32.5, 18.7),
    ("granite3.3-8b", "granite3.3:8b", 36.8, "31.4 to 32.5", 47.7, 42.9),
]


def pct(x):
    return "-" if x is None else f"{x * 100:.0f}%"


def main():
    rows = []
    for slug, name, gen_min, pr_min, mm_min, imp_s in RUNS:
        p = RESULTS / f"app-{slug}-score.json"
        if not p.exists():
            continue
        s = json.loads(p.read_text())
        g, h = s["generation"], s["generation"]["hallucination_check"]
        pr = (s["pr_coverage"] or {}).get("final") or {}
        mm = s.get("mindmap") or {}
        im = s.get("impact") or {}
        rows.append((name, gen_min, g["cases_kept"], h["hallucinated_cases"], h["clean_cases"], g["requirement_coverage"].get("rate"),
                     pr_min, pr.get("precision"), pr.get("recall"), pr.get("false_claims"),
                     mm_min, mm.get("exact_rate"), mm.get("covered_precision"), mm.get("covered_recall"),
                     len(mm.get("false_covered") or []), imp_s, im.get("model_flagged_golden"), im.get("grounded_rows")))
    print("| Model | Generation min | Cases kept | Invented facts (cases) | Clean cases | Requirements covered |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r[0]} | {r[1]:.1f} | {r[2]} | {r[3]} ({pct(r[3] / r[2])}) | {r[4]} ({pct(r[4] / r[2])}) | {pct(r[5])} |")
    print("\n| Model | PR job minutes | PR precision | PR recall | PR false claims | Mind Map min | Exact status | Covered precision | Covered recall | False covered | Impact s | Impact: model flags on golden | Impact: grounded rows |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r[0]} | {r[6]} | {r[7]:.2f} | {r[8]:.2f} | {r[9]} | {r[10]:.1f} | {pct(r[11])} | {r[12]:.2f} | {r[13]:.2f} | {r[14]} | {r[15]:.0f} | {r[16]} | {r[17]} |")


if __name__ == "__main__":
    main()
