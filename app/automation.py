
from __future__ import annotations

import json
import re
import tarfile
from typing import Iterable

import size_limits
from core.config import GITLAB_BASE_URL

# ---------------------------------------------------------------- framework detect
_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec|specs|e2e|cypress|cy|playwright|features?|stories|scenarios)/"
    r"|(?:test_|_test|\.test\.|\.spec\.|\.cy\.|\.feature$)",
    re.IGNORECASE,
)

# In a repo that also holds application code these folders are usually product code or
# docs (src/features/login/, docs/features/), so there the folder alone proves nothing.
_AMBIGUOUS_TEST_DIR_RE = re.compile(r"(?:^|/)(?:features?|stories|scenarios)(?=/)",
                                    re.IGNORECASE)

_SKIP_DIRS = re.compile(r"(?:^|/)(?:node_modules|\.git|dist|build|out|\.next|coverage)/")
_ALLOWED_EXT = re.compile(r"\.(?:ts|tsx|js|jsx|py|rb|java|kt|go|cs|feature|md|json)$", re.IGNORECASE)
MAX_FILES = 400
MAX_FILE_BYTES = 200_000


def is_test_path(p: str, mixed_repo: bool = False) -> bool:
    """`mixed_repo`: the repo holds application code as well as tests, so folder names
    that only mean "tests" inside a dedicated test repo are not enough on their own."""
    if not p:
        return False
    if _SKIP_DIRS.search(p):
        return False
    if not _ALLOWED_EXT.search(p):
        return False
    if mixed_repo:
        p = _AMBIGUOUS_TEST_DIR_RE.sub("", p)
    return bool(_TEST_FILE_RE.search(p))


def detect_framework(path: str, content: str) -> str:
    p = (path or "").lower()
    if p.endswith(".feature"):
        return "Cucumber"
    if p.endswith(".md"):
        return "Markdown"
    if p.endswith(".json"):
        return "JSON"
    if "playwright" in content or "@playwright/test" in content or "page.locator(" in content:
        return "Playwright"
    if "cypress" in content or "cy.visit(" in content or ".cy." in p:
        return "Cypress"
    if "import pytest" in content or re.search(r"^def test_", content, re.M):
        return "Pytest"
    if "@Test" in content and re.search(r"public\s+(class|void)\b", content):
        return "JUnit / TestNG"
    if "describe(" in content or "it(" in content or "test(" in content:
        return "Jest / Mocha"
    return "Other"


# ---------------------------------------------------------------- test extract
# Each extracted test carries its CODE (`body`), not just its name: automation coverage is
# decided by what the test does and asserts (automation_verify.py), never by a similar title.
# `describe(...)` / `test.describe(...)` blocks are suites, not tests: their names become the
# test's `suite` context and are never matched on their own. `test.step(...)` is part of a test.
_JS_TEST = re.compile(
    r"(?<![\w.$])(?P<kw>it|test|xit|fit|specify)(?:\.(?P<mod>only|skip|fixme|fail|slow|concurrent|todo))?"
    r"\s*\(\s*(?P<q>['\"`])(?P<title>[^'\"`\n][^'\"`\n]{1,300})(?P=q)",
)
_JS_SUITE = re.compile(
    r"(?<![\w.$])(?P<kw>test\.describe|describe|xdescribe|fdescribe|context|suite)"
    r"(?:\.(?P<mod>only|skip|serial|parallel|fixme|configure))?"
    r"\s*\(\s*(?P<q>['\"`])(?P<title>[^'\"`\n][^'\"`\n]{1,300})(?P=q)",
)
_PY_FN = re.compile(r"^(?P<indent>[ \t]*)(?:async\s+)?def\s+(?P<name>test_[a-zA-Z0-9_]+)\s*\(", re.M)
_PY_SKIP = re.compile(r"@(?:pytest\.mark\.skip\b(?!if)|unittest\.skip\b(?!If|Unless))")
_JAVA_TEST = re.compile(r"@(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate)\b")
_JAVA_METHOD = re.compile(
    r"\s*(?:(?:public|protected|private|static|final|synchronized|default)\s+)*"
    r"(?:<[^>]*>\s*)?[\w.<>\[\],?\s]*?\b(?P<name>[A-Za-z_]\w*)\s*\(")
_JAVA_DISPLAY = re.compile(r"@DisplayName\(\s*\"(?P<t>[^\"]{1,240})\"\s*\)")
_JAVA_SKIP = re.compile(r"@(?:Disabled|Ignore)\b")
_FEATURE = re.compile(r"^\s*(?:Scenario(?:\s+Outline)?|Example):\s*(?P<t>.+)$", re.M)
_FEATURE_BOUNDARY = re.compile(r"^\s*(?:Scenario(?:\s+Outline)?|Example|Feature|Rule):", re.M)
_FEATURE_NAME = re.compile(r"^\s*Feature:\s*(?P<t>.+)$", re.M)
_MD_TC = re.compile(r"^(?:#+\s*|[-*]\s*)(?:TC[-_ ]?\d+[:\-\s]+)?(?P<t>[^\n]{6,200})$", re.M | re.IGNORECASE)
_JSON_KEYS = ("testcases", "test_cases", "tests", "cases", "scenarios", "items",
              "api_tests", "e2e_tests", "ui_validations", "edge_cases", "business_tests")
MAX_BODY_CHARS = 6000      # code kept per test; enough for a long e2e flow
_SCAN_LIMIT = 40000         # never scan further than this for the end of one block


# A `/` starts a regex literal (not division) after one of these, or at the start of a line.
_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^")


def _span_of_call(content: str, open_paren: int, stop: int | None = None) -> tuple[int, bool]:
    """(end, closed): index just past the `)` that closes the call whose `(` is at `open_paren`.

    Tracks (), {}, [] and skips strings, template literals, regex literals and comments, so a
    test's whole callback is captured however deeply it nests. Scanning never goes past
    `stop` (the next test's declaration: tests don't nest) or the scan limit; `closed` is
    False when it had to stop there, i.e. the end could not be found with certainty.
    """
    n = min(len(content), open_paren + _SCAN_LIMIT, stop if stop is not None else len(content))
    depth, i, prev = 0, open_paren, ""
    while i < n:
        ch = content[i]
        if ch in "\"'`":
            q, i = ch, i + 1
            while i < n and content[i] != q:
                if content[i] == "\n" and q != "`":
                    break           # an unclosed ' or " never spans lines (JSX text: Don't)
                i += 2 if content[i] == "\\" else 1
        elif ch == "/" and i + 1 < n and content[i + 1] == "/":
            nl = content.find("\n", i)
            i = n if nl == -1 else nl
            continue
        elif ch == "/" and i + 1 < n and content[i + 1] == "*":
            end = content.find("*/", i + 2)
            i = n if end == -1 else end + 1
        elif ch == "/" and (prev in _REGEX_BEFORE or prev == ""):
            i += 1
            in_class = False
            while i < n and content[i] != "\n":
                c = content[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "[":
                    in_class = True
                elif c == "]":
                    in_class = False
                elif c == "/" and not in_class:
                    break
                i += 1
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return i + 1, True
        if not ch.isspace():
            prev = ch
        i += 1
    return n, False


def _line_of(content: str, pos: int) -> int:
    return content.count("\n", 0, pos) + 1


def _humanize(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.replace("test_", "", 1)).replace("_", " ").strip()


def _js_tests(content: str) -> list[dict]:
    suites = []
    for m in _JS_SUITE.finditer(content):
        paren = content.index("(", m.start("kw"))
        end, _ = _span_of_call(content, paren)
        suites.append((m.start(), end, m.group("title").strip(),
                       m.group("kw").startswith("x") or m.group("mod") in ("skip", "fixme")))
    found = list(_JS_TEST.finditer(content))
    out = []
    for k, m in enumerate(found):
        paren = content.index("(", m.start("kw"))
        # tests never nest, so a test ends before the next one starts, whatever the scanner says
        nxt = found[k + 1].start() if k + 1 < len(found) else None
        end, closed = _span_of_call(content, paren, stop=nxt)
        inside = [s for s in suites if s[0] < m.start() < s[1]]
        out.append({
            "title": m.group("title").strip(), "line": _line_of(content, m.start()),
            "body": content[m.start():end][:MAX_BODY_CHARS], "span": (m.start(), end),
            "uncertain": not closed,
            "suite": " › ".join(s[2] for s in inside),
            "skipped": (m.group("kw") == "xit" or m.group("mod") in ("skip", "fixme", "todo")
                        or any(s[3] for s in inside)),
        })
    return out


def _py_skip_marked(src: str) -> bool:
    return bool(_PY_SKIP.search(src))


def _py_tests_ast(content: str) -> list[dict] | None:
    """pytest/unittest tests located with `ast` (exact function extent, class- and
    module-level skips). None when the file doesn't parse; the caller falls back."""
    import ast
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return None
    lines = content.splitlines(keepends=True)
    offsets, pos = [], 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln)
    offsets.append(pos)

    def seg(a, b):       # lines a..b, 1-based inclusive
        return "".join(lines[a - 1:b])

    module_skip = False
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark"
                                                for t in node.targets):
            module_skip = module_skip or bool(re.search(r"pytest\.mark\.skip\b(?!if)",
                                                        seg(node.lineno, node.end_lineno)))
    out = []

    def visit(nodes, cls_name="", cls_skip=False):
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                deco = seg(node.decorator_list[0].lineno, node.lineno - 1) if node.decorator_list else ""
                visit(node.body, node.name, cls_skip or _py_skip_marked(deco))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                deco = seg(first, node.lineno - 1) if node.decorator_list else ""
                start = offsets[first - 1]
                end = offsets[min(node.end_lineno, len(lines))]
                out.append({"title": _humanize(node.name), "line": node.lineno,
                            "body": content[start:end][:MAX_BODY_CHARS], "span": (start, end),
                            "uncertain": False, "suite": cls_name,
                            "skipped": module_skip or cls_skip or _py_skip_marked(deco)})
    visit(tree.body)
    return out


def _py_tests(content: str) -> list[dict]:
    parsed = _py_tests_ast(content)
    if parsed is not None:
        return parsed
    # fallback for files `ast` can't read: indentation-based, marked uncertain
    lines = content.splitlines(keepends=True)
    out = []
    for m in _PY_FN.finditer(content):
        indent = len(m.group("indent").expandtabs())
        first = _line_of(content, m.start()) - 1
        last = first + 1
        while last < len(lines):
            ln = lines[last]
            if ln.strip() and len(ln) - len(ln.lstrip()) <= indent and not ln.lstrip().startswith((")", "]", "}", "#")):
                break
            last += 1
        deco_start = first
        while deco_start > 0 and lines[deco_start - 1].lstrip().startswith("@"):
            deco_start -= 1
        decorators = "".join(lines[deco_start:first])
        start = sum(len(x) for x in lines[:deco_start])
        end = sum(len(x) for x in lines[:last])
        out.append({"title": _humanize(m.group("name")), "line": first + 1,
                    "body": content[start:end][:MAX_BODY_CHARS], "span": (start, end),
                    "uncertain": True, "suite": "", "skipped": _py_skip_marked(decorators)})
    return out


def _code_boundaries(content: str) -> list[int]:
    """Positions of `;`, `{`, `}` outside strings and comments (Java/Kotlin), so an
    annotation like @Disabled("flaky; see X") is not cut at the `;` in its string."""
    out, i, n = [], 0, len(content)
    while i < n:
        ch = content[i]
        if ch == '"' and content.startswith('"""', i):
            end = content.find('"""', i + 3)
            i = n if end == -1 else end + 3
            continue
        if ch in "\"'":
            i += 1
            while i < n and content[i] != ch and content[i] != "\n":
                i += 2 if content[i] == "\\" else 1
        elif content.startswith("//", i):
            nl = content.find("\n", i)
            i = n if nl == -1 else nl
            continue
        elif content.startswith("/*", i):
            end = content.find("*/", i + 2)
            i = n if end == -1 else end + 1
        elif ch in ";{}":
            out.append(i)
        i += 1
    return out


def _annotations_before(content: str, pos: int, bounds: list[int]) -> str:
    import bisect
    k = bisect.bisect_left(bounds, pos)
    start = bounds[k - 1] + 1 if k else 0
    return content[start:pos]


def _skip_annotations(content: str, i: int) -> int:
    """Index after any annotations (with arguments) starting at or after `i`."""
    while True:
        m = re.compile(r"\s*@[\w.]+").match(content, i)
        if not m:
            return i
        i = m.end()
        par = re.compile(r"\s*\(").match(content, i)
        if par:
            i, _ = _span_of_call(content, par.end() - 1)


def _java_tests(content: str) -> list[dict]:
    bounds = _code_boundaries(content)
    class_skip = False
    for cm in re.finditer(r"\bclass\s+\w+", content):
        if _JAVA_SKIP.search(_annotations_before(content, cm.start(), bounds)):
            class_skip = True
    found = list(_JAVA_TEST.finditer(content))
    out = []
    for k, m in enumerate(found):
        after = _skip_annotations(content, m.end())
        par = re.compile(r"\s*\(").match(content, m.end())
        if par:                           # @Test(groups = ...) arguments
            after = _skip_annotations(content, _span_of_call(content, par.end() - 1)[0])
        mm = _JAVA_METHOD.match(content, after)
        if not mm:
            continue
        brace = content.find("{", mm.end())
        if brace == -1:
            continue
        nxt = found[k + 1].start() if k + 1 < len(found) else None
        end, closed = _span_of_call(content, brace, stop=nxt)
        annotations = _annotations_before(content, m.start(), bounds) + content[m.start():mm.start()]
        disp = _JAVA_DISPLAY.search(annotations)
        out.append({"title": disp.group("t") if disp else _humanize(mm.group("name")),
                    "line": _line_of(content, m.start()),
                    "body": content[m.start():end][:MAX_BODY_CHARS], "span": (m.start(), end),
                    "uncertain": not closed, "suite": "",
                    "skipped": class_skip or bool(_JAVA_SKIP.search(annotations))})
    return out


def _cucumber_tests(content: str) -> list[dict]:
    feat_match = _FEATURE_NAME.search(content)
    feature_name = (feat_match.group("t") or "").strip() if feat_match else ""
    bounds = [b.start() for b in _FEATURE_BOUNDARY.finditer(content)] + [len(content)]
    out = []
    for m in _FEATURE.finditer(content):
        end = next((b for b in bounds if b > m.start()), len(content))
        before = content[:m.start()].rstrip().splitlines()
        tags = before[-1] if before and before[-1].lstrip().startswith("@") else ""
        out.append({"title": m.group("t").strip(), "line": _line_of(content, m.start()),
                    "body": content[m.start():end][:MAX_BODY_CHARS], "span": (m.start(), end),
                    "uncertain": False, "suite": feature_name,
                    "skipped": bool(re.search(r"@(?:skip|ignore|wip|disabled)\b", tags, re.I))})
    return out


def _postman_body(obj: dict) -> str:
    """A Postman item as plain text: request line plus its test script, one line each, so
    a check quoted by the reviewer matches the code as written (not JSON-escaped)."""
    req = obj.get("request") or {}
    url = req.get("url")
    if isinstance(url, dict):
        url = url.get("raw") or "/".join(url.get("path") or [])
    lines = [str(obj.get("name") or ""), f"{req.get('method', '')} {url or ''}".strip()]
    for ev in obj.get("event") or []:
        if isinstance(ev, dict) and ev.get("listen") == "test":
            ex = (ev.get("script") or {}).get("exec") or []
            lines.extend(ex if isinstance(ex, list) else str(ex).splitlines())
    return "\n".join(str(x) for x in lines)[:MAX_BODY_CHARS]


def file_context(content: str, tests: list[dict]) -> str:
    """The file without its tests' own code: imports, hooks (beforeEach, fixtures),
    module-level set-up. Classification looks at a test's body plus this shared part, so a
    stub inside one test no longer marks every other test in the file."""
    spans = sorted(t["span"] for t in tests if t.get("span"))
    parts, pos = [], 0
    for a, b in spans:
        if a > pos:
            parts.append(content[pos:a])
        pos = max(pos, b)
    parts.append(content[pos:])
    return "".join(parts)


def extract_tests(path: str, content: str, framework: str) -> list[dict]:
    """Return [{title, line, body, suite, skipped}] for the tests in this file.

    `body` is the test's own code (or scenario text), capped at MAX_BODY_CHARS. A best-effort
    extractor that understands each framework's usual declaration style.
    """
    out: list[dict] = []
    seen = set()

    def _add(t: dict):
        title = (t.get("title") or "").strip().strip("`'\"")
        key = (title.lower(), t.get("suite", "").lower())
        if 4 <= len(title) <= 240 and key not in seen:
            seen.add(key)
            out.append({"title": title, "line": t.get("line", 0), "body": t.get("body", ""),
                        "suite": t.get("suite", ""), "skipped": bool(t.get("skipped")),
                        "span": t.get("span"), "uncertain": bool(t.get("uncertain"))})

    if framework == "Cucumber":
        for t in _cucumber_tests(content):
            _add(t)
        return out

    if framework == "Markdown":
        # documented (manual) cases: kept so the scan shows them, never counted as automation
        for m in _MD_TC.finditer(content):
            _add({"title": m.group("t").strip(), "line": _line_of(content, m.start()),
                  "body": m.group(0)})
        return out

    if framework == "JSON":
        try:
            data = json.loads(content)
        except Exception:  # noqa: BLE001
            return out

        def _walk(obj):
            if isinstance(obj, dict):
                if "title" in obj and isinstance(obj["title"], str):
                    _add({"title": obj["title"], "body": json.dumps(obj)[:MAX_BODY_CHARS]})
                elif "name" in obj and isinstance(obj["name"], str) and ("request" in obj or "event" in obj):
                    _add({"title": obj["name"], "body": _postman_body(obj)})  # Postman item
                for k in _JSON_KEYS:
                    if k in obj and isinstance(obj[k], list):
                        for it in obj[k]:
                            _walk(it)
                for k, v in obj.items():
                    if k not in _JSON_KEYS and isinstance(v, (dict, list)):
                        _walk(v)
            elif isinstance(obj, list):
                for it in obj:
                    _walk(it)

        _walk(data)
        return out

    if framework == "Pytest":
        for t in _py_tests(content):
            _add(t)
        return out

    if framework == "JUnit / TestNG":
        for t in _java_tests(content):
            _add(t)
        return out

    # JS / TS / Playwright / Cypress / Jest / Mocha / WebdriverIO: same syntax surface.
    for t in _js_tests(content):
        _add(t)
    return out


# ---------------------------------------------------------------- tar walk
def files_from_tarball(tar_bytes: bytes,
                       mixed_repo: bool = False) -> Iterable[tuple[str, str]]:
    """Yield (relative_path, content_text) for likely test files in a GitHub
    tarball. Skips non-test paths, dotfiles, vendored deps, oversize files.
    `mixed_repo` — see is_test_path()."""
    yielded = 0
    with tarfile.open(fileobj=size_limits.as_fileobj(tar_bytes), mode="r:gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            # GitHub tarballs root is `owner-repo-<sha>/`; strip first segment.
            parts = member.name.split("/", 1)
            rel = parts[1] if len(parts) == 2 else parts[0]
            if not is_test_path(rel, mixed_repo):
                continue
            if (member.size or 0) > MAX_FILE_BYTES:
                continue
            try:
                f = tar.extractfile(member)
                if not f:
                    continue
                data = f.read()
                if not data:
                    continue
                try:
                    text = data.decode("utf-8", errors="replace")
                except Exception:  # noqa: BLE001
                    continue
                yield rel, text
                yielded += 1
                if yielded >= MAX_FILES:
                    break
            except Exception:  # noqa: BLE001
                continue


# ---------------------------------------------------------------- URL helpers
def build_blob_url(git_provider: str, repo_full_name: str, default_branch: str,
                   file_path: str, line: int | None = None) -> str:
    if not (repo_full_name and default_branch and file_path):
        return ""
    p = file_path.lstrip("/")
    if (git_provider or "").lower() == "gitlab":
        url = f"{GITLAB_BASE_URL}/{repo_full_name}/-/blob/{default_branch}/{p}"
        if line:
            url += f"#L{line}"
        return url
    url = f"https://github.com/{repo_full_name}/blob/{default_branch}/{p}"
    if line:
        url += f"#L{line}"
    return url


def build_commit_url(git_provider: str, repo_full_name: str, sha: str,
                     file_path: str | None = None) -> str:
    if not (repo_full_name and sha):
        return ""
    if (git_provider or "").lower() == "gitlab":
        base = f"{GITLAB_BASE_URL}/{repo_full_name}/-/commit/{sha}"
    else:
        base = f"https://github.com/{repo_full_name}/commit/{sha}"
    if file_path:
        # Anchor to the file diff section on GitHub commit pages.
        import hashlib as _h
        anchor = _h.sha256(file_path.encode()).hexdigest()[:32]
        base += f"#diff-{anchor}"
    return base
