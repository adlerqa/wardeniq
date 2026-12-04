"""A deterministic check of generated test cases against the four documents.

The keyword coverage in generation_metrics says whether a case MENTIONS a requirement. It cannot
say whether the case is RIGHT. This module looks for the ways a small model is wrong that a
program can see without judgement, by comparing each case with the API specification and the
other documents. The same checks run on every model, so the counts are comparable.

HARD flags (the case contradicts the documents or invents something; these make a case count as
hallucinated):
  invented_endpoint   it calls `METHOD /path` that the API specification does not define
  wrong_status        it expects an HTTP status the specification does not give for that endpoint
                      (401, 429 and 413 are allowed everywhere; they are global rules)
  invented_role       it uses a role word (admin, host, vendor, ...) that none of the documents use
  invented_number     it states a number with a unit ("45 minutes") that appears in no document
SOFT flags (the case is weak or useless, but not necessarily false):
  placeholder         an expected result such as "The expected behavior occurs."
  title_mismatch      the steps share almost no words with the title (the body belongs elsewhere)
  duplicate           the same endpoint and expected status as an earlier case in the same run

WHAT IT CANNOT SEE: a wrong behaviour that uses valid endpoints, codes and numbers, an invented
UI detail ("with a confidence score"), or a wrong reason. A person rates those. These counts are
a floor for hallucination, not a ceiling, and each flag is listed so it can be checked.
"""
import re

METHODS = "GET|POST|PUT|PATCH|DELETE"
HTTP_CODES = {200, 201, 204, 400, 401, 402, 403, 404, 409, 410, 413, 422, 429, 500}
GLOBAL_CODES = {401, 429, 413}
ROLE_CANDIDATES = ["admin", "administrator", "host", "vendor", "seller", "merchant", "moderator",
                   "manager", "superuser", "staff member", "owner", "operator", "cashier",
                   "affiliate", "partner"]
PLACEHOLDERS = ("the expected behavior occurs", "the request can be executed")
STOPWORDS = set("""the and for with that this when then given should must will can not are was has have from
into only also each both over after before still able same does done been being they them their there these
those any all its but you your would could may might than less more user users customer customers verify
that cases case test tests order orders cart check checks response status api returns return receives
receive request requests successfully successful valid payload expected behavior occurs""".split())
UNIT_PATTERN = re.compile(r"\b(\d[\d,]*)\s*(minutes?|hours?|days?|seconds?|characters?|percent|%|"
                          r"items?|cards?|attempts?|requests?|months?)\b", re.IGNORECASE)
ENDPOINT_PATTERN = re.compile(rf"\b({METHODS})\s+(/api/v[12]/[A-Za-z0-9_\-./{{}}:]*)")
STATUS_PATTERN = re.compile(r"\b([1-5]\d{2})\b")


def _norm_path(path):
    path = path.split("?")[0].rstrip(".,;:)")
    path = re.sub(r"\{[^}]*\}", "{}", path)
    path = re.sub(r"/:[A-Za-z_]+", "/{}", path)
    return path


def _path_regex(path):
    return re.compile("^" + re.escape(path).replace(re.escape("{}"), "[^/]+") + "$")


def build_reference(doc_texts):
    """What the documents define: endpoints with their allowed status codes, role words, numbers."""
    api = next((t for name, t in doc_texts.items() if "api" in name.lower()), "")
    endpoints = {}
    lines = api.splitlines()
    current = None
    for line in lines:
        match = re.match(rf"^({METHODS})\s+(/api/v2/[^\s?]*)", line)     # an unindented heading line
        if match:
            current = (match.group(1), _norm_path(match.group(2)))
            endpoints.setdefault(current, set())
            continue
        if line.startswith("#"):
            current = None
            continue
        if current:
            for code in re.findall(r"\b(\d{3})\b", line):
                if int(code) in HTTP_CODES:
                    endpoints[current].add(int(code))
    everything = " ".join(doc_texts.values()).lower()
    numbers = set()
    for number, unit in UNIT_PATTERN.findall(everything):
        numbers.add((number.replace(",", ""), unit.rstrip("s").lower()))
    integers = {int(n) for n in re.findall(r"(?<![\d.,$])(\d{1,4})(?![\d.,])", everything)}
    return {"endpoints": endpoints, "text": everything, "integers": integers,
            "roles_used": {r for r in ROLE_CANDIDATES if re.search(rf"\b{re.escape(r)}\b", everything)},
            "numbers": numbers}


def _case_text(case):
    parts = [str(case.get("title") or "")]
    pre = case.get("preconditions")
    parts.extend([pre] if isinstance(pre, str) else [str(x) for x in (pre or [])])
    for step in case.get("steps") or []:
        if isinstance(step, dict):
            parts.extend([str(step.get("action") or ""), str(step.get("expected") or "")])
        else:
            parts.append(str(step))
    return "\n".join(parts)


def _matching_endpoints(method, path, reference):
    """Spec endpoints (same method) whose path equals the case's path, with `{}` matching any segment."""
    case_path = _norm_path(path)
    return [key for key in reference["endpoints"]
            if key[0] == method and (key[1] == case_path or _path_regex(key[1]).match(case_path))]


def _tokens(text):
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOPWORDS}


def check_case(case, reference):
    text = _case_text(case)
    low = text.lower()
    flags = []
    found = ENDPOINT_PATTERN.findall(text)
    allowed_codes = set(GLOBAL_CODES)
    matched_any = False
    for method, path in found:
        keys = _matching_endpoints(method, path, reference)
        if not keys:
            flags.append(("invented_endpoint", f"{method} {_norm_path(path)}"))
            continue
        matched_any = True
        for key in keys:
            allowed_codes |= reference["endpoints"][key]
    if matched_any:
        for code in sorted({int(c) for c in STATUS_PATTERN.findall(text)} & HTTP_CODES):
            if code not in allowed_codes:
                flags.append(("wrong_status", f"{code} is not given for the endpoint(s) used"))
    for role in ROLE_CANDIDATES:
        if role not in reference["roles_used"] and re.search(rf"\b{re.escape(role)}\b", low):
            flags.append(("invented_role", role))
    for number, unit in UNIT_PATTERN.findall(text):
        key = (number.replace(",", ""), unit.rstrip("s").lower())
        # a boundary test legitimately uses a number one away from a documented limit (21 items,
        # 31 days, a 61st request), so a number within 1 of a documented one is not invented
        same_unit = [int(n) for n, u in reference["numbers"] if u == key[1]]
        pool = same_unit or reference["integers"]     # a unit the documents never count: any number
        near = any(abs(n - int(key[0])) <= 1 for n in pool)
        if key not in reference["numbers"] and not near \
                and not (unit == "%" and number in reference["text"]):
            flags.append(("invented_number", f"{number} {unit}"))
    steps = case.get("steps") or []
    for step in steps:
        expected = str(step.get("expected") if isinstance(step, dict) else step).lower()
        if any(p in expected for p in PLACEHOLDERS):
            flags.append(("placeholder", expected[:60]))
            break
    title_words = _tokens(str(case.get("title") or ""))
    body_words = _tokens(" ".join(str(s.get("action") if isinstance(s, dict) else s) +
                                  " " + str(s.get("expected") if isinstance(s, dict) else "")
                                  for s in steps))
    if title_words and len(title_words & body_words) / len(title_words) < 0.25:
        flags.append(("title_mismatch", "steps share few words with the title"))
    return flags


HARD = {"invented_endpoint", "wrong_status", "invented_role", "invented_number"}


def check_cases(case_details, doc_texts):
    """Flags for every case, and per-run counts. `case_details` is the runner's `case_details`."""
    reference = build_reference(doc_texts)
    per_case, seen = [], set()
    for index, case in enumerate(case_details or [], start=1):
        flags = check_case(case, reference)
        text = _case_text(case)
        eps = tuple(sorted({(m, _norm_path(p)) for m, p in ENDPOINT_PATTERN.findall(text)}))
        codes = tuple(sorted({int(c) for c in STATUS_PATTERN.findall(text)} & HTTP_CODES))
        signature = (eps, codes)
        if eps and signature in seen:
            flags.append(("duplicate", "same endpoint and status as an earlier case"))
        seen.add(signature)
        per_case.append({"index": index, "title": case.get("title"),
                         "flags": [{"flag": f, "detail": d} for f, d in flags]})
    total = len(per_case)
    by_flag = {}
    for item in per_case:
        for flag in {x["flag"] for x in item["flags"]}:
            by_flag[flag] = by_flag.get(flag, 0) + 1
    hard_cases = sum(1 for item in per_case if any(x["flag"] in HARD for x in item["flags"]))
    clean = sum(1 for item in per_case if not item["flags"])
    return {"method": "deterministic-checks", "cases": total, "by_flag": by_flag,
            "hallucinated_cases": hard_cases,
            "hallucination_rate": round(hard_cases / total, 4) if total else None,
            "clean_cases": clean,
            "clean_rate": round(clean / total, 4) if total else None,
            "per_case": per_case}
