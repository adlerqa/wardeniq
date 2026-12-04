#!/usr/bin/env python3
"""Score one model's run INSIDE the real wardenIQ app against the frozen answer keys.

The app was driven through its UI (one feature per model, the same four documents, the same 41
golden cases, the real GitHub PRs #1-#5). This reads what the app stored, with no model call:

  * generation   the cases the model wrote: hallucination checker, requirement coverage, traps
  * PR coverage  the five PR jobs vs the PR answer key (fixture PR A-E = real PR #1-#5)
  * Mind Map     the per-case verdicts vs the Mind Map key
  * change impact the cases the MODEL flagged (the tier the LLM decides), vs the commit key

    python scripts/score_app_run.py --model qwen2.5:7b --feature 6b06d2b87f93179271415578 \
        --project 6b06851d1a08a7dc7ea7b715

Writes docs/eval-results/app-<model>-raw.json (what the app stored) and app-<model>-score.json.
Honest limit for change impact: the branch the app reads holds 15 commits, the key covers 9, so
only the model's own flags (tier "ai") are scored; the grounded tiers are deterministic and do not
depend on the model.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests" / "eval"))

EXPORT = r'''
import json, os, sys
import pymongo
from bson import ObjectId
fid, pid = sys.argv[1], sys.argv[2]
db = pymongo.MongoClient(os.environ.get("MONGO_URI") or os.environ["MONGO_URI_BUNDLED"])[os.environ.get("DB_NAME", "wardeniq")]
steps = {}
def step_text(sid):
    if sid not in steps:
        s = db["test_steps"].find_one({"_id": sid}) or db["test_steps"].find_one({"_id": ObjectId(sid)}) or {}
        steps[sid] = {"action": s.get("action", ""), "expected": s.get("expected", "")}
    return steps[sid]
cases = []
for c in db["test_cases"].find({"source_feature_id": fid}):
    tags = c.get("tags") or []
    gc = next((t for t in tags if t.startswith("GC-")), None)
    cases.append({"id": str(c["_id"]), "title": c.get("title"), "type": c.get("type"), "tags": tags, "gc": gc,
                  "golden": "golden" in tags, "preconditions": c.get("preconditions", ""),
                  "steps": [step_text(s) for s in c.get("step_ids", [])]})
prs = []
for d in db["pr_coverage"].find({"feature_id": fid}):
    pr = db["pull_requests"].find_one({"_id": ObjectId(d["pr_id"])}) or {}
    prs.append({"number": pr.get("number"), "notice": d.get("notice"), "covered": d.get("covered", []),
                "updated_at": d.get("updated_at")})
cc = db["code_coverage"].find_one({"feature_id": fid}) or {}
ca = db["commit_analysis"].find_one({"project_id": pid, "feature_id": fid}, sort=[("_id", -1)]) or {}
jobs = []
for j in db["jobs"].find({"project_id": pid}):
    if j.get("feature_id") in (fid, None):
        jobs.append({"id": str(j["_id"]), "type": j.get("type"), "label": j.get("label"), "status": j.get("status"),
                     "created_at": j.get("created_at"), "updated_at": j.get("updated_at"), "usage": j.get("usage"),
                     "feature_id": j.get("feature_id"), "error": j.get("error")})
print(json.dumps({"cases": cases, "pr": prs, "mindmap": cc.get("result"), "mindmap_updated": cc.get("updated_at"),
                  "impact": {"results": ca.get("results", []), "commits": ca.get("commits", []),
                             "params": ca.get("params"), "created_at": ca.get("created_at")},
                  "jobs": jobs}, default=str))
'''


def export(feature, project):
    out = subprocess.run(["docker", "exec", "-i", "warden-app", "python", "-", feature, project],
                         input=EXPORT, capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def score_generation(raw):
    import ecommerce_fixture as fx
    import ecommerce_checks
    from tests.eval import generation_metrics as metrics
    gen = [c for c in raw["cases"] if not c["golden"]]
    texts = [metrics.case_text(c) for c in gen]
    docs = {p.name: p.read_text() for p in sorted((ROOT / "examples" / "ecommerce-benchmark").glob("0*.md"))}
    cov = metrics.requirement_coverage(fx.REQUIREMENTS, texts)
    out = {"cases_kept": len(gen), "hallucination_check": ecommerce_checks.check_cases(gen, docs),
           "requirement_coverage": {k: v for k, v in cov.items() if k != "uncovered_ids"},
           "coverage_by_source": metrics.coverage_by_source(fx.REQUIREMENTS, cov),
           "traps": metrics.trap_hits(texts, fx.SUPERSEDED, fx.OUT_OF_SCOPE),
           "duplicates": metrics.duplicate_titles([c["title"] for c in gen])}
    return out


def score_prs(raw):
    import ecommerce_pr_fixtures as prfx
    import eval_pr_coverage as prcov
    from app import hunk_evidence, grounding
    gc_of = {c["id"]: c["gc"] for c in raw["cases"] if c["golden"]}
    per_pr = []
    for item in sorted(raw["pr"], key=lambda x: x["number"] or 0):
        pr = prfx.PRS[(item["number"] or 1) - 1]
        prod, _t, _i = grounding.classify_diff_files(pr["files"])
        prod_files = [f for f in pr["files"] if f["filename"] in set(prod)]
        hunks = {h["id"]: h["code"] for h in hunk_evidence.split_hunks(prod_files)}
        answers = [{"test_case_id": gc_of[e["test_case_id"]], "status": e.get("status"), "hunks": e.get("hunks") or []}
                   for e in item["covered"] if e.get("test_case_id") in gc_of]
        per_pr.append({"pr": pr["id"], "real_number": item["number"], "title": pr["title"], "trap": pr.get("trap"),
                       "score": {"final": prcov.score(pr, answers, hunks)}})
    return {"per_pr": per_pr, "final": prcov.summarize(per_pr, "final") if per_pr else None}


def score_mindmap(raw):
    import eval_code_analysis as ca
    cases = ((raw.get("mindmap") or {}).get("cases")) or []
    gc_of = {c["id"]: c["gc"] for c in raw["cases"] if c["golden"]}
    results = [{"test_case_id": gc_of[c.get("test_case_id") or c.get("case_id")], "status": c.get("status"),
                "files": c.get("files") or [], "rationale": c.get("rationale", "")}
               for c in cases if (c.get("test_case_id") or c.get("case_id")) in gc_of]
    if not results:
        return None
    return ca.score_mindmap(results)


def score_impact(raw):
    import ecommerce_code_fixtures as codefx
    rows = (raw.get("impact") or {}).get("results") or []
    gc_of = {c["id"]: c["gc"] for c in raw["cases"] if c["golden"]}
    expected = codefx.impact_union(codefx.build_commits())
    ai = sorted({gc_of.get(r.get("case_id")) or r.get("case_id") for r in rows if r.get("tier") == 5})
    ai_golden = [g for g in ai if g in expected or (g or "").startswith("GC-")]
    right = [g for g in ai_golden if g in expected]
    return {"rows": len(rows), "commits_in_window": len((raw.get("impact") or {}).get("commits") or []),
            "model_flagged": len(ai), "model_flagged_golden": len(ai_golden), "model_right": right,
            "model_false_alarms": [g for g in ai_golden if g not in expected],
            "model_precision": round(len(right) / len(ai_golden), 4) if ai_golden else None,
            "grounded_rows": sum(1 for r in rows if r.get("tier") != 5),
            "note": "window held more commits than the key covers; only the model's own flags are scored"}


def job_times(raw):
    by_type = {}
    for j in raw["jobs"]:
        by_type.setdefault(j["type"], []).append(
            {"seconds": round((j["updated_at"] or 0) - (j["created_at"] or 0), 1), "status": j["status"], "id": j["id"]})
    return by_type


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True)
    ap.add_argument("--feature", required=True)
    ap.add_argument("--project", default="6b06851d1a08a7dc7ea7b715")
    args = ap.parse_args(argv)
    slug = args.model.replace(":", "-")
    raw = export(args.feature, args.project)
    out_dir = ROOT / "docs" / "eval-results"
    (out_dir / f"app-{slug}-raw.json").write_text(json.dumps(raw, indent=1, default=str))
    score = {"model": args.model, "feature": args.feature, "generation": score_generation(raw),
             "pr_coverage": score_prs(raw), "mindmap": score_mindmap(raw), "impact": score_impact(raw),
             "jobs": job_times(raw)}
    mm = score["mindmap"]
    if mm:
        mm.pop("per_case", None) if False else None
    (out_dir / f"app-{slug}-score.json").write_text(json.dumps(score, indent=1, default=str))
    g, p = score["generation"], score["pr_coverage"].get("final") or {}
    h = g["hallucination_check"]
    print(f"{args.model}: {g['cases_kept']} cases kept, {h['hallucinated_cases']} flagged ({h['hallucination_rate']:.0%}); "
          f"requirements covered {g['requirement_coverage'].get('rate')}")
    print(f"  PR coverage: precision {p.get('precision')} recall {p.get('recall')} false claims {p.get('false_claims')}")
    if mm:
        print(f"  Mind Map: exact {mm['exact_rate']} covered precision {mm['covered_precision']} "
              f"recall {mm['covered_recall']} false covered {mm['false_covered']}")
    print(f"  impact: {score['impact']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
