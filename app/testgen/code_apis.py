"""API endpoints for test generation, read from the project's code index.

Jira tickets describe behaviour, not endpoints, so a feature built only from tickets got no
API tests at all: asking the model for endpoints made them up (see
tests/test_jira_only_generation.py). The endpoints exist, in the code the project has already
indexed for the Mind Map. This module finds the ones that belong to a feature, without asking
a model for any of them:

1. Every endpoint declared in the code index is a candidate. Declarations are read with
   regular expressions: Express/Koa/Gin routes, FastAPI/Flask/NestJS decorators, Spring
   mappings and Go HandleFunc (the patterns grounding.py uses for diffs), plus Firebase Cloud
   Functions (`exports.name = functions.https.onRequest(...)` or `onCall(...)`), which have
   no route string at all.
2. The feature text is split into its tickets (or documents), because an epic often gathers
   unrelated stories, and each is matched on its own.
3. A ticket whose pull requests are known (their title or branch names its key) gets the
   endpoints declared in the files those PRs changed, and the endpoints whose handler calls a
   function defined there (a helper module often holds the logic an endpoint exposes). When
   its PRs changed no endpoint, as for a UI-only story, it gets none.
4. A ticket with no known PR yet falls back to similarity, strictly: the endpoint must rank
   among the best few for the ticket's text (BM25 over the handler code fused with cosine),
   call a function from the code most similar to the ticket, AND share a rare word with it.

At most TESTGEN_CODE_API_LIMIT endpoints (default 12) are returned: those backed by pull
requests first, then the rest, taken from the tickets in turn. Each carries its handler code, so the API prompt takes request fields, status codes and
response keys from the implementation instead of guessing them.
"""
import os
import re

from core.logging_setup import get_logger
from coverage import contains_token, extract_key, is_test_file
from grounding import _ENDPOINT_RX, _bm25_tokens, cosine

log = get_logger(__name__)

DEFAULT_LIMIT = 12
PR_PER_SECTION = 3          # endpoints per ticket when its PRs are known
FALLBACK_PER_SECTION = 1    # endpoints per ticket matched by similarity only
FALLBACK_RANK = 10          # ... and only from this many best-ranked endpoints
SECTION_CHARS = 3000
MAX_SECTIONS = 30
HANDLER_CODE_CHARS = 1500
HELPER_HITS = 30
MAX_HELPER_CALLERS = 3
RARE_NAME_SHARE = 50        # a name word counts if at most 1 in this many endpoints use it

# Firebase Cloud Functions over HTTP: v1 `functions.https.onRequest(` / `onCall(`, v2 bare
# `onRequest(` / `onCall(`, assigned to `exports.name` or `export const name`.
_FIREBASE_RX = re.compile(
    r"(?:\bexports\.|\bexport\s+const\s+)(\w+)\s*=\s*(?:functions\s*\.\s*)?(?:https\s*\.\s*)?"
    r"(onCall|onRequest)\s*\(")

# A cheap Mongo-side filter so only chunks that can declare an endpoint are loaded.
_PREFILTER = (
    r"(exports\.|export\s+const\s+)\w+\s*=\s*(functions\s*\.\s*)?(https\s*\.\s*)?on(Call|Request)\s*\("
    r"|\.(get|post|put|patch|delete)\s*\(\s*['\"]/"
    r"|@(Get|Post|Put|Patch|Delete|Request)Mapping"
    r"|HandleFunc\s*\(")

_METHOD_CHECK_RX = re.compile(
    r"""\b(?:req|request)\.method\s*(?:===?|!==?)\s*['"](GET|POST|PUT|PATCH|DELETE)['"]""", re.I)

# Functions a file defines, so endpoints that call them can be found (one hop).
_DEFINED_NAME_RX = re.compile(
    r"(?:^|\n)\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*(\w+)"
    r"|(?:^|\n)\s*(?:export\s+)?(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|\w+\s*=>)"
    r"|\bexports\.(\w+)\s*="
    r"|(?:^|\n)\s*(?:async\s+)?def\s+(\w+)")

# Words too common in endpoint names to show that one belongs to a ticket.
_GENERIC_WORDS = {
    "get", "set", "list", "create", "update", "delete", "remove", "add", "fetch", "load",
    "save", "check", "handle", "handler", "api", "v1", "v2", "data", "item", "items", "all",
    "by", "id", "for", "to", "of", "the", "and", "on", "in", "is", "new", "run", "test",
    "user", "users", "request", "response", "http", "https", "call", "index", "main",
}


def _limit() -> int:
    try:
        return max(0, int(os.getenv("TESTGEN_CODE_API_LIMIT", DEFAULT_LIMIT)))
    except ValueError:
        return DEFAULT_LIMIT


def _http_method(handler: str, declared: str | None) -> tuple[str, str]:
    """The method a handler answers, and what that is based on."""
    if declared and declared.upper() not in {"ALL", "USE", "ANY", "REQUEST"}:
        return declared.upper(), "declared"
    checked = _METHOD_CHECK_RX.search(handler or "")
    if checked:
        return checked.group(1).upper(), "method check in the handler"
    if re.search(r"\b(?:req|request)\.body\b", handler or ""):
        return "POST", "the handler reads a request body"
    if re.search(r"\b(?:req|request)\.query\b", handler or ""):
        return "GET", "the handler reads query parameters only"
    return "POST", "default for an HTTP function"


# The next top-level statement: where a handler's code ends.
_TOP_LEVEL_RX = re.compile(
    r"\n(?=(?:exports\.|module\.exports|export\s|(?:async\s+)?function\b|const\s|let\s|var\s"
    r"|class\s|@|def\s|async\s+def\s|router\.|app\.))")


def _handler_body(text: str, start: int, decl_end: int) -> str:
    """The code of one endpoint: from its declaration to the next top-level statement, so
    helpers that sit between two endpoints are not taken as part of either."""
    nxt = _TOP_LEVEL_RX.search(text, decl_end)
    return text[start:nxt.start() if nxt else len(text)]


def declared_endpoints(text: str) -> list[dict]:
    """Endpoints declared in a piece of source code: [{name, method, endpoint, kind,
    method_basis, body}], `body` being the endpoint's own code (see _handler_body). A
    Firebase function's endpoint is /<exported name>, its URL path on the functions host; a
    callable (onCall) is always called with POST."""
    out, seen = [], set()
    text = text or ""
    matches = list(_FIREBASE_RX.finditer(text))
    for n, m in enumerate(matches):
        name, kind = m.group(1), m.group(2)
        body = _handler_body(text, m.start(), m.end())
        if kind == "onCall":
            method, basis = "POST", "Firebase callable functions are called with POST"
        else:
            method, basis = _http_method(body, None)
        key = (method, f"/{name}")
        if key not in seen:
            seen.add(key)
            out.append({"name": name, "method": method, "endpoint": f"/{name}",
                        "kind": f"firebase_{kind}", "method_basis": basis, "body": body})
    for method_group, path_group, rx in _ENDPOINT_RX:
        for m in rx.finditer(text):
            path = m.group(path_group)
            if not path or not path.startswith("/"):
                continue
            body = _handler_body(text, m.start(), m.end())
            method, basis = _http_method(body, m.group(method_group) if method_group else None)
            key = (method, path)
            if key not in seen:
                seen.add(key)
                out.append({"name": path, "method": method, "endpoint": path,
                            "kind": "route", "method_basis": basis, "body": body})
    return out


def defined_names(text: str) -> set:
    """Functions defined in a piece of code (names of six characters or more)."""
    names = set()
    for m in _DEFINED_NAME_RX.finditer(text or ""):
        name = next((g for g in m.groups() if g), "")
        if len(name) >= 6 and name.lower() not in _GENERIC_WORDS:
            names.add(name)
    return names


def _name_words(decl: dict) -> set:
    return {t for t in _bm25_tokens(decl["name"]) if t not in _GENERIC_WORDS}


def sections(feature_text: str) -> list[tuple[str, str]]:
    """The feature text split into its tickets or documents at the headings the feature
    builder writes (`### Jira: KEY ...`, `### Document: ...`, `### Pasted requirement`):
    [(title, text)]. Headings inside a ticket ("### Acceptance criteria") stay with it, and
    a feature with none of these headings is one section."""
    out = []
    for part in re.split(r"(?m)^(?=### (?:Jira:|Document:|Pasted requirement))", feature_text or ""):
        part = part.strip()
        if len(part) < 80:
            continue
        out.append((part.splitlines()[0].lstrip("# ").strip()[:120], part[:SECTION_CHARS]))
    return out[:MAX_SECTIONS] or [("feature", (feature_text or "")[:SECTION_CHARS])]


class _Index:
    """The project's declared endpoints, loaded once per generation."""

    def __init__(self, store, project_id: str, embedder):
        self.store, self.project_id, self.embedder = store, project_id, embedder
        self.coll = store.code_chunks
        rows = list(self.coll.find({"project_id": project_id, "text": {"$regex": _PREFILTER}},
                                   {"repo": 1, "path": 1, "text": 1, "embedding": 1, "_id": 0}))
        self.units = []
        for row in rows:
            for decl in declared_endpoints(row.get("text") or ""):
                self.units.append({"repo": row.get("repo") or "", "path": row.get("path") or "",
                                   "decl": decl, "vector": row.get("embedding"),
                                   "tokens": set(re.findall(r"\w+", decl["body"]))})
        counts: dict = {}
        for unit in self.units:
            for word in _name_words(unit["decl"]):
                counts[word] = counts.get(word, 0) + 1
        self.word_count = counts
        self.rare_cap = max(1, len(self.units) // RARE_NAME_SHARE)
        self._prs = None

    # ---- evidence: the ticket's pull requests ----
    def pr_files(self, key: str) -> set:
        """(repo, path) of implementation files changed by PRs whose title or branch names
        the ticket key."""
        if self._prs is None:
            try:
                self._prs = list(self.store.prs.find(
                    {"project_id": self.project_id},
                    {"title": 1, "head_ref": 1, "changed_files": 1, "repo_full_name": 1, "_id": 0}))
            except Exception:  # noqa: BLE001 -- no PR store: similarity only
                self._prs = []
        files = set()
        for pr in self._prs:
            if contains_token(f"{pr.get('title') or ''} {pr.get('head_ref') or ''}", key):
                repo = pr.get("repo_full_name") or ""
                files |= {(repo, p) for p in pr.get("changed_files") or [] if not is_test_file(p)}
        return files

    def names_in(self, files: set) -> set:
        """Functions defined in the given files, read from the code index."""
        paths = sorted({path for _repo, path in files})
        if not paths:
            return set()
        names = set()
        for row in self.coll.find({"project_id": self.project_id, "path": {"$in": paths}},
                                  {"repo": 1, "path": 1, "text": 1, "_id": 0}):
            if (row.get("repo") or "", row.get("path") or "") in files:
                names |= defined_names(row.get("text") or "")
        return names

    def similar_helper_names(self, query_vec) -> set:
        """Functions defined in the files most similar to the text that declare no endpoint
        (the helpers holding its logic)."""
        if not query_vec:
            return set()
        try:
            from store.base import VECTOR_INDEX
            rows = self.coll.aggregate([
                {"$vectorSearch": {"index": VECTOR_INDEX, "path": "embedding",
                                   "queryVector": query_vec, "numCandidates": HELPER_HITS * 10,
                                   "limit": HELPER_HITS,
                                   "filter": {"project_id": {"$eq": self.project_id}}}},
                {"$project": {"repo": 1, "path": 1, "text": 1, "_id": 0}}])
            files = {(row.get("repo") or "", row.get("path") or "") for row in rows
                     if not declared_endpoints(row.get("text") or "")}
            return self.names_in(files)
        except Exception as exc:  # noqa: BLE001 -- vector search unavailable
            log.info("[TestGen][code-apis] similar helpers skipped: %s", exc)
            return set()

    def callers_weight(self, names: set) -> dict:
        """{name: weight} for functions few endpoints call: a helper that many call (an
        account lookup, a CORS wrapper) is shared plumbing, not one ticket's logic."""
        out = {}
        for name in names:
            n = sum(1 for unit in self.units if name in unit["tokens"])
            if 0 < n <= MAX_HELPER_CALLERS:
                out[name] = 1.0 / n
        return out

    # ---- ranking ----
    def rank(self, text: str, query_vec, indices: list) -> list:
        """`indices` best first for `text`: BM25 over each endpoint's own handler code fused
        (RRF) with the cosine of the chunk holding it."""
        if not indices:
            return []
        lexical = semantic = None
        try:
            from rank_bm25 import BM25Okapi
            bm = BM25Okapi([_bm25_tokens(f"{self.units[i]['path']} {self.units[i]['decl']['body']}")
                            for i in indices])
            scores = bm.get_scores(_bm25_tokens(text))
            lexical = sorted(range(len(indices)), key=lambda j: scores[j], reverse=True)
        except Exception:  # noqa: BLE001 -- rank_bm25 missing: semantic order only
            pass
        if query_vec and all(self.units[i]["vector"] for i in indices):
            sims = [cosine(query_vec, self.units[i]["vector"]) for i in indices]
            semantic = sorted(range(len(indices)), key=lambda j: sims[j], reverse=True)
        rrf = [0.0] * len(indices)
        for order in (lexical, semantic):
            for rank, j in enumerate(order or []):
                rrf[j] += 1.0 / (60 + rank)
        return [indices[j] for j in sorted(range(len(indices)), key=lambda j: rrf[j], reverse=True)]

    def embed(self, text: str):
        try:
            return self.embedder.embed(text[:SECTION_CHARS], task="query")
        except Exception:  # noqa: BLE001 -- lexical ranking still works
            return None

    # ---- one ticket ----
    def pick(self, title: str, text: str) -> list:
        """[(unit index, why, backed by pull requests)] for one ticket or document, best
        first."""
        key = extract_key(title)
        files = self.pr_files(key) if key else set()
        if files:
            changed = [i for i, u in enumerate(self.units) if (u["repo"], u["path"]) in files]
            weights = self.callers_weight(self.names_in(files))
            calling = [i for i, u in enumerate(self.units)
                       if i not in changed and any(n in u["tokens"] for n in weights)]
            query_vec = self.embed(text)
            # Declared in a changed file is direct evidence; calling changed code is one hop.
            order = self.rank(text, query_vec, changed) + self.rank(text, query_vec, calling)
            changed_set = set(changed)
            return [(i, f"declared in a file {key}'s pull requests changed" if i in changed_set
                     else f"calls code {key}'s pull requests changed", True)
                    for i in order[:PR_PER_SECTION]]
        query_vec = self.embed(text)
        order = self.rank(text, query_vec, list(range(len(self.units))))[:FALLBACK_RANK]
        weights = self.callers_weight(self.similar_helper_names(query_vec))
        words = {t for t in _bm25_tokens(text) if t not in _GENERIC_WORDS}
        out = []
        for i in order:
            unit = self.units[i]
            calls = any(n in unit["tokens"] for n in weights)
            rare = any(self.word_count.get(w, 0) <= self.rare_cap
                       for w in _name_words(unit["decl"]) & words)
            if calls and rare:
                out.append((i, "no pull request yet; calls code similar to the ticket and its "
                               "name shares a rare word with it", False))
        return out[:FALLBACK_PER_SECTION]


def code_api_surface(store, embedder, project_id: str, feature_text: str,
                     limit: int | None = None) -> list[dict]:
    """The endpoints in the project's indexed code that belong to the feature, in the
    api_surface shape, taken from its tickets in turn. [] when the project has no code
    index, nothing matches, or the lookup fails: this must never break generation."""
    limit = _limit() if limit is None else limit
    if getattr(store, "code_chunks", None) is None or not project_id or not limit \
            or not (feature_text or "").strip():
        return []
    try:
        index = _Index(store, project_id, embedder)
        if not index.units:
            return []
        picks = [(title, index.pick(title, text)) for title, text in sections(feature_text)]
    except Exception as exc:  # noqa: BLE001
        log.warning("[TestGen][code-apis] lookup failed: %s", exc)
        return []
    # Endpoints backed by pull requests come first; within each group the tickets take turns,
    # so every ticket gets its best endpoint before any ticket gets a second one.
    backed = [[c for c in chosen if c[2]] for _title, chosen in picks]
    similar = [[c for c in chosen if not c[2]] for _title, chosen in picks]
    rounds = [(picks[n][0], group[n][turn])
              for group in (backed, similar)
              for turn in range(max((len(g) for g in group), default=0))
              for n in range(len(group)) if turn < len(group[n])]
    out, seen = [], set()
    for title, (i, why, _backed) in rounds:
        unit = index.units[i]
        decl = unit["decl"]
        key = (decl["method"], decl["endpoint"])
        if key in seen:
            continue
        seen.add(key)
        source = f"{unit['repo']}:{unit['path']}"
        out.append({
            "method": decl["method"],
            "endpoint": decl["endpoint"],
            "complexity": "medium",
            "source": "code",
            "kind": decl["kind"],
            "method_basis": decl["method_basis"],
            "source_file": source,
            "evidence_quote": f"Declared in code: {source} ({decl['kind']} {decl['name']})",
            "matched_to": title,
            "matched_by": why,
            "handler_code": decl["body"][:HANDLER_CODE_CHARS],
        })
        if len(out) >= limit:
            break
    log.info("[TestGen][code-apis] %d endpoint(s) in the code index, %d section(s), kept %s",
             len(index.units), len(picks), [f"{a['method']} {a['endpoint']}" for a in out])
    return out
