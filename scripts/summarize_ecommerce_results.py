#!/usr/bin/env python3
"""Put the e-commerce benchmark result files side by side, one row per model.

Reads docs/eval-results/ecommerce-*-<model>-<tag>*.json (the files the three runners write),
and prints a markdown table per test: test-case generation, PR gap analysis, Mind Map and
change impact. Nothing here is estimated: every number comes from a result file.

A generation file saved before the hallucination check existed is re-checked offline against the
documents with the same checker (tests/eval/ecommerce_checks.py), so every model is judged the
same way; the output marks those rows.

    python scripts/summarize_ecommerce_results.py                 # every model found
    python scripts/summarize_ecommerce_results.py --tag m4        # only files tagged m4
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "eval"))

RESULTS = ROOT / "docs" / "eval-results"
CORPUS = ROOT / "examples" / "ecommerce-benchmark"
KINDS = {
    "generation": "ecommerce-corpus-v2-generation-",
    "pr": "ecommerce-corpus-v1-pr-coverage-",
    "code": "ecommerce-code-analysis-",
}


def _name_and_tag(stem, prefix):
    """'qwen2.5-7b-m4' -> ('qwen2.5-7b', 'm4'); a '-dryrun' suffix is kept as a label."""
    rest = stem[len(prefix):]
    m = re.match(r"^(?P<model>.+?)-(?P<tag>m4|l40s)(?P<extra>(?:-[a-z]+)*)$", rest)
    if not m:
        return rest, "", ""
    return m["model"], m["tag"], m["extra"].lstrip("-")


def load_all(tag_filter):
    found = {}
    for kind, prefix in KINDS.items():
        for path in sorted(RESULTS.glob(prefix + "*.json")):
            model, tag, extra = _name_and_tag(path.stem, prefix)
            if tag_filter and tag != tag_filter:
                continue
            data = json.loads(path.read_text())
            if not data.get("runs"):
                continue
            if extra == "repeats":
                found.setdefault((model, tag), {}).setdefault(kind, {}).setdefault("more", []).extend(
                    r for r in data["runs"] if r.get("complete"))
                continue
            label = f"{model} (think {extra.split('think-')[1]})" if extra.startswith("think-") else model
            entry = found.setdefault((label, tag), {}).setdefault(kind, {})
            entry.update({"run": data["runs"][0], "meta": data["meta"], "extra": extra, "file": path.name})
    return found


def _docs():
    return {p.name: p.read_text() for p in sorted(CORPUS.glob("0*.md"))}


def hallucination(gen):
    """The run's own check, or the same check applied offline to a file that predates it."""
    run = gen["run"]
    check = run.get("hallucination_check")
    if check:
        return check, False
    import ecommerce_checks  # noqa: E402  (tests/eval is on sys.path above)
    details = run.get("case_details") or []
    if not details:
        return None, False
    return ecommerce_checks.check_cases(details, _docs()), True


def _runs(entry):
    """The seed-42 run (when there is one) plus the extra repeats."""
    return ([entry["run"]] if entry.get("run") else []) + list(entry.get("more", []))


def spread(values, fmt):
    """mean (min to max) over the runs; a single run shows just its value."""
    values = [v for v in values if v is not None]
    if not values:
        return "-"
    if len(values) == 1:
        return fmt(values[0])
    return f"{fmt(sum(values) / len(values))} ({fmt(min(values))} to {fmt(max(values))})"


def pct(x):
    return "-" if x is None else f"{x * 100:.0f}%"


def f2(x):
    return "-" if x is None else f"{x:.2f}"


def minutes(seconds):
    return "-" if seconds is None else f"{seconds / 60:.1f}"


def generation_rows(found):
    out = ["| Model | Run | Minutes | Tokens/s | Cases kept | Hallucinated | Clean | Requirements covered | PRD | API | Policy | UX |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (model, tag), kinds in sorted(found.items()):
        gen = kinds.get("generation")
        if not gen or not gen.get("run"):
            continue
        run = gen["run"]
        check, rescored = hallucination(gen)
        by = run.get("coverage_by_source") or {}
        rc = run.get("requirement_coverage") or {}
        docs = ["01-checkout-payment-prd.md", "02-order-payment-api-spec.md",
                "03-returns-refunds-policy.md", "04-ux-acceptance-and-meeting-notes.md"]

        def doc_rate(name):
            entry = by.get(name) or {}
            if isinstance(entry, dict):
                return entry.get("rate", entry.get("covered_rate"))
            return None
        calls = run.get("llm_calls") or {}
        kept = len(run.get("persisted_cases") or run.get("case_details") or [])
        hall = f"{check['hallucinated_cases']}/{check['cases']} ({pct(check['hallucination_rate'])})" if check else "-"
        clean = pct(check["clean_rate"]) if check else "-"
        note = " (re-checked offline)" if rescored else ""
        out.append(f"| {model} | {tag}{('-' + gen['extra']) if gen['extra'] else ''} | "
                   f"{minutes((run.get('timings') or {}).get('total_seconds'))} | {calls.get('tokens_per_second', '-')} | "
                   f"{kept} | {hall}{note} | {clean} | {pct(rc.get('rate', rc.get('requirement_coverage_rate')))} | "
                   + " | ".join(pct(doc_rate(d)) for d in docs) + " |")
    return out


def pr_rows(found):
    out = ["| Model | Run | Runs | Seconds | Precision | Recall | False claims | Evidence cited correctly |",
           "|---|---|---|---|---|---|---|---|"]
    for (model, tag), kinds in sorted(found.items()):
        pr = kinds.get("pr")
        if not pr or not _runs(pr):
            continue
        runs = _runs(pr)
        finals = [((r.get("summary") or {}).get("final") or {}) for r in runs]
        out.append(f"| {model} | {tag}{('-' + pr.get('extra')) if pr.get('extra') else ''} | {len(runs)} | "
                   f"{spread([r.get('total_seconds') for r in runs], lambda v: f'{v:.0f}')} | "
                   f"{spread([f.get('precision') for f in finals], f2)} | "
                   f"{spread([f.get('recall') for f in finals], f2)} | "
                   f"{spread([f.get('false_claims') for f in finals], lambda v: f'{v:.1f}')} | "
                   f"{spread([f.get('evidence_rate') for f in finals], pct)} |")
    return out


def code_rows(found):
    out = ["| Model | Run | Runs | Mind Map seconds | Exact status | Covered precision | Covered recall | False covered | "
           "Impact seconds | Impact precision | Impact recall | False alarms |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (model, tag), kinds in sorted(found.items()):
        ca = kinds.get("code")
        if not ca or not _runs(ca):
            continue
        runs = _runs(ca)
        mms = [r.get("mindmap") or {} for r in runs]
        scs = [m.get("score") or {} for m in mms]
        ims = [r.get("impact") or {} for r in runs]
        sms = [i.get("summary") or {} for i in ims]
        out.append(f"| {model} | {tag}{('-' + ca.get('extra', '')) if ca.get('extra') else ''} | {len(runs)} | "
                   f"{spread([m.get('seconds') for m in mms], lambda v: f'{v:.0f}')} | "
                   f"{spread([s.get('exact_rate') for s in scs], pct)} | "
                   f"{spread([s.get('covered_precision') for s in scs], f2)} | "
                   f"{spread([s.get('covered_recall') for s in scs], f2)} | "
                   f"{spread([len(s.get('false_covered') or []) for s in scs], lambda v: f'{v:.1f}')} | "
                   f"{spread([i.get('seconds') for i in ims], lambda v: f'{v:.0f}')} | "
                   f"{spread([x.get('per_commit_precision') for x in sms], f2)} | "
                   f"{spread([x.get('per_commit_recall') for x in sms], f2)} | "
                   f"{spread([x.get('false_alarms') for x in sms], lambda v: f'{v:.0f}')} |")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tag", default="", help="only files tagged m4 or l40s")
    args = ap.parse_args(argv)
    found = load_all(args.tag)
    if not found:
        print("no result files found in docs/eval-results", file=sys.stderr)
        return 1
    print("## Test-case generation\n")
    print("\n".join(generation_rows(found)))
    print("\n## PR gap analysis\n")
    print("\n".join(pr_rows(found)))
    print("\n## Mind Map and change impact\n")
    print("\n".join(code_rows(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
