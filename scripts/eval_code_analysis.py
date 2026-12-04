#!/usr/bin/env python3
"""Mind Map and Code Analysis (change impact) evaluation for the e-commerce benchmark.

wardenIQ has two jobs that read code. Both normally fetch a repository from GitHub or GitLab;
this runner gives them a fixed made-up repository instead, so every model reads exactly the
same code and the right answers are known (tests/eval/ecommerce_code_fixtures.py).

  mindmap   The "Mind Map" job (app/workers/codeanalysis_worker.py::_codeanalysis_worker):
            index the code (split into function chunks, embed them), retrieve with hybrid
            BM25 + cosine ranking, and ask the model, through cov.review_code_coverage, whether
            each test case is covered, partial or uncovered in the code. Scored against the key.
  impact    The "Code Analysis" job (_analyze_worker): for recent commits, match cases to the
            changes with the grounded tiers, then ask the model, through cov.analyze_impact,
            which of the remaining cases are impacted and how risky. Run once over all nine
            commits together (how the app uses it) and once per commit (so a commit that changes
            nothing can be seen to impact nothing).

WHAT IS REAL: the retrieval, the prompts, the model call, the app's own grounding checks and
verdict handling. WHAT IS NOT: no GitHub or GitLab, no database, the code and the commits are
fixed, and the cases are written by a person. `_commit_change_summary` below is a copy of the
function of the same name in codeanalysis_worker.py (that module cannot be imported without the
app's live state); keep them in step.

HOW ANSWERS ARE CHECKED
  mindmap  per case: exact status match against the key; a `covered` verdict where the key says
           partial or uncovered is a FALSE COVERED claim (the model said the code does something
           it does not: the hallucination that matters); the model's citation is `evidence_ok`
           only if a file it cites really contains the code that proves the key's status.
  impact   per run: precision and recall of the impacted cases against the key, false alarms
           (impact claimed for a commit whose key is empty), and risk agreement.

It needs Ollama with the model and the embedding model pulled (never downloads anything) and no
database. It reads no API keys. Exit status: 0 all repeats ran, 1 a repeat failed, 2 bad options
or a failed pre-flight check.

EXAMPLE
    python scripts/eval_code_analysis.py --model qwen2.5:7b --suite both --repeats 1 \\
        --out docs/eval-results/code-analysis-qwen2.5-7b.json
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import eval_generation as base  # noqa: E402  (also puts the repo root and app/ on sys.path)
import contracts  # noqa: E402
import coverage as cov  # noqa: E402
import extract as extractmod  # noqa: E402
import grounding  # noqa: E402
import usage  # noqa: E402
from embeddings import Embedder  # noqa: E402
from tests.eval import ecommerce_code_fixtures as codefx  # noqa: E402
from tests.eval import ecommerce_fixture as docsfx  # noqa: E402
from tests.eval import generation_metrics as metrics  # noqa: E402

SCHEMA_VERSION = 1
EvalError = base.EvalError
SUITES = ("mindmap", "impact", "both")


# --------------------------------------------------------------------------- Mind Map
def build_index(embedder, files=None):
    """The code index the job builds: function chunks with embeddings, tests and non-code left out."""
    files = codefx.load_repo() if files is None else files
    code_files = [(p, t) for p, t in files
                  if Path(p).suffix.lower() in extractmod.CODE_EXT]
    mem, skipped_tests, skipped_non_impl = [], 0, 0
    for path, text in code_files:
        if cov.is_test_file(path):
            skipped_tests += 1
            continue
        if cov.is_non_implementation_file(path, text):
            skipped_non_impl += 1
            continue
        for chunk in grounding.chunk_code_by_function(text, path):
            mem.append((codefx.REPO_NAME, path, chunk, embedder.embed(chunk)))
    return {"mem": mem, "all_files": [{"path": p, "text": t} for p, t in code_files],
            "tests_skipped": skipped_tests, "non_impl_skipped": skipped_non_impl}


def _likely_impl_path(path):
    """Copy of `likely_impl_path` in _codeanalysis_worker: drop docs, fixtures, migrations."""
    p = (path or "").lower()
    noisy = ("/load-test/", "/loadtest/", "/benchmark/", "/bench/", "/perf/", "/performance/",
             "/storybook/", "/fixtures/", "/fixture/", "/mocks/", "/mock/", "/examples/",
             "/sample/", "/samples/", "/docs/", "/doc/", "/prisma/migrations/", "/migrations/",
             "/seed/", "/seeds/")
    if any(part in p for part in noisy):
        return False
    return not p.endswith((".snap", ".md", ".txt", ".sql"))


def retrieve_excerpts(index, embedder, cases, feature_text):
    """Hybrid retrieval exactly as the job does it for one feature."""
    mem = index["mem"]
    case_titles = [c.get("title", "") for c in cases]
    eps = [ep["path"] for c in cases for ep in grounding.case_endpoints(c) if ep.get("path")]
    query_text = " ".join([feature_text] + case_titles + eps)[:3500]
    q = embedder.embed(query_text[:3000], task="query")
    pool = [m for m in mem if _likely_impl_path(m[1])] or list(mem)
    texts = [f"{p} {t}" for (_r, p, t, _e) in pool]
    vecs = [e for (_r, _p, _t, e) in pool]
    order = grounding.hybrid_rank_indices(query_text, texts, q, vecs, top_k=len(pool))
    chosen = [pool[i] for i in order]
    return [{"repo": r, "path": p, "text": t} for (r, p, t, _e) in chosen]


def score_mindmap(results, key=None, repo_text=None):
    """Compare the model's per-case verdicts with the key."""
    key = codefx.KEY if key is None else key
    repo_text = dict(codefx.load_repo()) if repo_text is None else repo_text
    by_id = {r["test_case_id"]: r for r in results}
    per_case, confusion = [], {}
    for cid, expected in key.items():
        got = by_id.get(cid) or {}
        status = got.get("status") or "uncovered"
        confusion[f"{expected['status']}->{status}"] = confusion.get(f"{expected['status']}->{status}", 0) + 1
        # the job records a cited file as "<owner>/<repo>:<path>" (whatever the connected repo is
        # called); the key and the repository fixture use the plain path
        cited = [f.split(":", 1)[1] if ":" in f and "/" in f.split(":", 1)[0] else f
                 for f in (got.get("files") or [])]
        cited = [f for f in cited if f in repo_text]
        evidence_ok = None
        if status == "covered" and expected["status"] == "covered":
            evidence_ok = any(snippet in repo_text[f] for f in cited for snippet in expected["evidence"])
        per_case.append({"case": cid, "expected": expected["status"], "got": status,
                         "exact": status == expected["status"], "cited": cited,
                         "evidence_ok": evidence_ok,
                         "false_covered": status == "covered" and expected["status"] != "covered",
                         "rationale": (got.get("rationale") or "")[:300]})
    claims = [p for p in per_case if p["got"] == "covered"]
    truth = [p for p in per_case if p["expected"] == "covered"]
    right = [p for p in claims if p["expected"] == "covered"]
    return {
        "cases": len(per_case),
        "exact_matches": sum(1 for p in per_case if p["exact"]),
        "exact_rate": metrics.rate(sum(1 for p in per_case if p["exact"]), len(per_case)),
        "covered_claims": len(claims), "covered_right": len(right),
        "covered_precision": metrics.rate(len(right), len(claims)),
        "covered_recall": metrics.rate(len(right), len(truth)),
        "false_covered": [p["case"] for p in per_case if p["false_covered"]],
        "false_covered_on_uncovered": [p["case"] for p in per_case
                                       if p["false_covered"] and p["expected"] == "uncovered"],
        "evidence_ok": sum(1 for p in right if p["evidence_ok"]),
        "evidence_rate": metrics.rate(sum(1 for p in right if p["evidence_ok"]), len(right)),
        "confusion": confusion, "per_case": per_case}


def run_mindmap(llm, embedder, index=None, cases=None):
    cases = codefx.CASES if cases is None else cases
    index = index or build_index(embedder)
    excerpts = retrieve_excerpts(index, embedder, cases, codefx.requirement_text())
    findings = contracts.find_orphaned_contract_reads(index["all_files"]) if index["all_files"] else []
    res = cov.review_code_coverage(llm, docsfx.FEATURE_NAME, codefx.requirement_text(), cases,
                                   excerpts, samples=1, contract_findings=findings)
    return res, {"chunks": len(index["mem"]), "excerpts": len(excerpts),
                 "tests_skipped": index["tests_skipped"], "non_impl_skipped": index["non_impl_skipped"],
                 "contract_findings": len(findings)}


# --------------------------------------------------------------------------- change impact
def _commit_change_summary(commits, max_chars=8000):
    """Copy of `_commit_change_summary` in codeanalysis_worker.py."""
    parts = []
    for c in commits:
        head = f"COMMIT {c.get('short', '')} [{c.get('repo', '')}] {c.get('message', '')}"
        body = [f"  {f['filename']} ({f.get('status', '')}, "
                f"+{f.get('additions', 0)}/-{f.get('deletions', 0)})\n{(f.get('patch') or '')[:800]}"
                for f in (c.get("files") or [])[:8]]
        parts.append(head + "\n" + "\n".join(body))
    return "\n\n".join(parts)[:max_chars]


def judge_impact(llm, commits, cases):
    """The job's two tiers for a set of commits: grounded matches, then the model on the rest."""
    gm = grounding.match_commit_changes(commits, cases, repo_files=[])
    grounded = {cid: m.get("risk", "medium") for cid, m in gm["matches"].items()}
    remaining = [c for c in cases if c["id"] not in gm["matched_ids"]]
    model = {}
    if remaining:
        res = cov.analyze_impact(llm, _commit_change_summary(commits), remaining)
        model = {x["test_case_id"]: x["risk"] for x in res.get("impacted", [])}
    return {"grounded": grounded, "model": model}


def score_impact(expected, grounded, model):
    """Precision, recall, false alarms and risk agreement for one set of commits."""
    final = {**model, **grounded}
    right = sorted(set(final) & set(expected))
    wrong = sorted(set(final) - set(expected))
    missed = sorted(set(expected) - set(final))
    return {"expected": dict(expected), "claimed": len(final), "right": right,
            "false_alarms": wrong, "missed": missed,
            "risk_agreement": sum(1 for c in right if final[c] == expected[c]),
            "model_claimed": sorted(model), "grounded_claimed": sorted(grounded)}


def run_impact(llm, cases=None, commits=None):
    cases = codefx.CASES if cases is None else cases
    commits = codefx.build_commits() if commits is None else commits
    windows = [("all nine commits", commits)] + [(c["id"] + " " + c["message"], [c]) for c in commits]
    out = []
    for label, subset in windows:
        calls_before = len(getattr(llm, "calls", []))
        started = time.perf_counter()
        judged = judge_impact(llm, subset, cases)
        expected = codefx.impact_union(subset)
        out.append({"window": label, "commits": [c["id"] for c in subset],
                    "seconds": round(time.perf_counter() - started, 3),
                    "score": score_impact(expected, judged["grounded"], judged["model"]),
                    "calls": getattr(llm, "calls", [])[calls_before:]})
    return out


def summarize_impact(windows):
    singles = windows[1:]
    claimed = sum(len(w["score"]["right"]) + len(w["score"]["false_alarms"]) for w in singles)
    right = sum(len(w["score"]["right"]) for w in singles)
    expected = sum(len(w["score"]["right"]) + len(w["score"]["missed"]) for w in singles)
    quiet = [w for w in singles if not w["score"]["expected"]]
    return {"per_commit_precision": metrics.rate(right, claimed),
            "per_commit_recall": metrics.rate(right, expected),
            "false_alarms": sum(len(w["score"]["false_alarms"]) for w in singles),
            "quiet_commits": len(quiet),
            "quiet_commits_with_false_alarm": sum(1 for w in quiet if w["score"]["false_alarms"]),
            "risk_agreement": metrics.rate(sum(w["score"]["risk_agreement"] for w in singles), right),
            "all_commits_window": {k: windows[0]["score"][k] for k in ("right", "false_alarms", "missed")}}


# --------------------------------------------------------------------------- repeats and output
def run_repeat(cfg, repeat, suite, *, llm_factory, embedder, clock=time.perf_counter):
    base.assert_isolated()
    seed = cfg.seed_for(repeat)
    run = {"repeat": repeat, "seed": seed, "suite": suite, "ok": False, "complete": False, "error": None}
    llm = None
    try:
        llm = llm_factory()
        usage.start()
        started = clock()
        with base.seeded_ollama(seed):
            if suite in ("mindmap", "both"):
                t0 = clock()
                res, info = run_mindmap(llm, embedder)
                calls = list(llm.calls)
                run["mindmap"] = {
                    "seconds": round(clock() - t0, 3), "index": info,
                    "score": score_mindmap(res.get("cases", [])),
                    "grounding": res.get("grounding"), "error": res.get("error"),
                    "verdicts": [{k: c.get(k) for k in ("test_case_id", "status", "files",
                                                        "rationale", "confidence", "needs_review",
                                                        "files_rejected")} for c in res.get("cases", [])],
                    "llm_calls": metrics.llm_call_summary(calls)}
                run["mindmap"]["calls"] = calls
            if suite in ("impact", "both"):
                before = len(llm.calls)
                t0 = clock()
                windows = run_impact(llm)
                run["impact"] = {"seconds": round(clock() - t0, 3), "summary": summarize_impact(windows),
                                 "windows": windows,
                                 "llm_calls": metrics.llm_call_summary(llm.calls[before:])}
        finished = clock()
        completeness = metrics.assess_completeness(list(llm.calls))
        run.update({"ok": True, "complete": completeness["complete"], "completeness": completeness,
                    "total_seconds": round(finished - started, 3),
                    "llm_calls": metrics.llm_call_summary(list(llm.calls))})
    except Exception as exc:  # noqa: BLE001
        run["error"] = base.safe_error(exc, cfg)
        calls = list(getattr(llm, "calls", []))
        run["completeness"] = {**metrics.assess_completeness(calls), "complete": False}
        run["completeness"]["reasons"].insert(0, "the repeat raised an exception before it finished")
    finally:
        usage.stop()
    return run


def build_meta(cfg, *, argv, digests, ollama_version, suite):
    return {
        "tool": "scripts/eval_code_analysis.py", "schema_version": SCHEMA_VERSION, "suite": suite,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": "python scripts/eval_code_analysis.py " + " ".join(base.redact_argv(argv)),
        "git": base.git_info(), "provider": cfg.provider, "model": cfg.model,
        "model_digest": (digests or {}).get(cfg.model),
        "embed_model": cfg.embed_model, "embed_model_digest": (digests or {}).get(cfg.embed_model),
        "fixture_sha256": codefx.fixture_hash(), "docs_fixture_sha256": docsfx.fixture_hash(),
        "cases": len(codefx.CASES), "repo_files": len(codefx.load_repo()),
        "commits": len(codefx.build_commits()),
        "run_parameters": {"repeats": cfg.repeats, "seed_base": cfg.seed,
                           "seed_rule": "seed_base + repeat - 1",
                           "call_timeout_seconds": cfg.call_timeout,
                           "output_cap_mode": base.output_cap_mode(cfg),
                           "think": base.think_mode()},
        "hardware": base.hardware_info(),
        "runtime": {"ollama_version": ollama_version, "ollama_host": base.urlparse(cfg.ollama_url).hostname,
                    "note": cfg.note or None},
    }


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True, help="model tag, e.g. qwen2.5:7b (must be pulled)")
    ap.add_argument("--suite", choices=SUITES, default="both")
    ap.add_argument("--ollama-url", default="http://localhost:11434")
    ap.add_argument("--embed-model", default="nomic-embed-text")
    ap.add_argument("--embed-dim", type=int, default=768)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--call-timeout", type=float, default=None, metavar="SECONDS")
    ap.add_argument("--max-output-tokens", type=base.parse_output_cap, default="pipeline",
                    metavar="pipeline|none|N")
    ap.add_argument("--think", type=base.parse_think, default="default", metavar="MODE",
                    help="thinking mode: default (send nothing), off, or low|medium|high")
    ap.add_argument("--capture-replies", action="store_true")
    ap.add_argument("--out", default="")
    ap.add_argument("--note", default="")
    args = ap.parse_args(argv)
    if args.repeats < 1:
        ap.error("--repeats must be at least 1")
    if args.call_timeout is not None and args.call_timeout <= 0:
        ap.error("--call-timeout must be a positive number of seconds")
    return args


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    args = parse_args(argv)
    base.set_think(args.think)
    cfg = base.EvalConfig(model=args.model, mongo_uri="", ollama_url=args.ollama_url,
                          embed_model=args.embed_model, embed_dim=args.embed_dim,
                          repeats=args.repeats, seed=args.seed, note=args.note,
                          call_timeout=args.call_timeout, output_cap=args.max_output_tokens,
                          capture_replies=args.capture_replies)
    try:
        base.assert_isolated()
        digests, ollama_version = base.preflight_ollama(cfg)
    except EvalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    embedder = Embedder(provider="ollama", model=cfg.embed_model, dim=cfg.embed_dim,
                        ollama_url=cfg.ollama_url)

    def llm_factory():
        return base.RecordingLLM(provider=cfg.provider, model=cfg.model, ollama_url=cfg.ollama_url,
                                 call_timeout=cfg.call_timeout, output_cap=cfg.output_cap,
                                 capture_replies=cfg.capture_replies)

    meta = build_meta(cfg, argv=argv, digests=digests, ollama_version=ollama_version, suite=args.suite)
    out_path = Path(args.out) if args.out else None
    runs = []
    for repeat in range(1, cfg.repeats + 1):
        print(f"[code-eval] repeat {repeat}/{cfg.repeats}  model={cfg.model}  suite={args.suite}", flush=True)
        run = run_repeat(cfg, repeat, args.suite, llm_factory=llm_factory, embedder=embedder)
        runs.append(run)
        if run["ok"]:
            line = f"[code-eval]   {run['total_seconds']}s"
            if "mindmap" in run:
                s = run["mindmap"]["score"]
                line += (f"  mindmap: exact={s['exact_rate']} covered precision={s['covered_precision']} "
                         f"recall={s['covered_recall']} false_covered={len(s['false_covered'])}")
            if "impact" in run:
                s = run["impact"]["summary"]
                line += (f"  impact: precision={s['per_commit_precision']} recall={s['per_commit_recall']} "
                         f"false_alarms={s['false_alarms']}")
            print(line, flush=True)
        else:
            print(f"[code-eval]   FAILED: {run['error']}", flush=True)
        if out_path:
            base.write_json_atomic(out_path, {"status": "finished" if repeat == cfg.repeats else "in_progress",
                                              "repeats_planned": cfg.repeats, "meta": meta, "runs": runs})
    if not out_path:
        print(json.dumps({"meta": meta, "runs": runs}, indent=2, default=str))
    return 0 if all(r["ok"] for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
