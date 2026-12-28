"""Pull plain text out of uploaded requirement docs: PDF, DOCX, Markdown/text;
and source files out of a GitHub repo tarball."""
import html as _htmllib
import io
import os
import re
import tarfile

import size_limits
from html.parser import HTMLParser


class _TextExtractor(HTMLParser):
    """Very small HTML→text pass for Confluence storage-format bodies."""
    _BLOCK = {"p", "br", "li", "tr", "div", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self._parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self._BLOCK:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self._parts.append(data)


def html_to_text(html_str: str) -> str:
    """Convert HTML (e.g. Confluence storage format) to readable plain text."""
    if not html_str:
        return ""
    p = _TextExtractor()
    try:
        p.feed(html_str)
        raw = "".join(p._parts)
    except Exception:  # noqa: BLE001  -- malformed markup: strip tags crudely
        raw = re.sub(r"<[^>]+>", " ", html_str)
    text = _htmllib.unescape(raw)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


_URL_RE = re.compile(r"https?://[^\s)>\]\"'}]+")


def urls_in_text(text: str) -> list:
    """All http(s) URLs written as visible text."""
    return _URL_RE.findall(text or "")


def pdf_links(data: bytes) -> list:
    """Every http(s) URL in a PDF — both clickable link annotations and visible-text URLs."""
    urls = []
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        for page in reader.pages:
            annots = page.get("/Annots")
            if annots:
                try:
                    for a in annots:
                        obj = a.get_object()
                        act = obj.get("/A")
                        if act is not None:
                            act = act.get_object() if hasattr(act, "get_object") else act
                            uri = act.get("/URI") if hasattr(act, "get") else None
                            if uri:
                                urls.append(str(uri))
                except Exception:  # noqa: BLE001
                    pass
            try:
                urls.extend(urls_in_text(page.extract_text() or ""))
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    # de-dupe, keep order, http(s) only
    out, seen = [], set()
    for u in urls:
        u = u.strip().rstrip(".,);")
        if u.startswith("http") and u not in seen:
            seen.add(u)
            out.append(u)
    return out


class _LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for k, v in attrs:
                if k == "href" and v:
                    self.links.append(v)


def extract_html_links(html_str: str, base_url: str = "") -> list:
    """Absolute http(s) links found in an HTML page (relative links resolved against base_url)."""
    from urllib.parse import urljoin, urlparse
    p = _LinkExtractor()
    try:
        p.feed(html_str or "")
    except Exception:  # noqa: BLE001
        return []
    out, seen = [], set()
    for href in p.links:
        u = urljoin(base_url, href) if base_url else href
        if urlparse(u).scheme in ("http", "https") and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def confluence_page_id_from_url(url: str):
    """Extract the numeric page id from a Confluence URL (…/pages/<id>/… or ?pageId=<id>),
    or accept a bare numeric id."""
    if not url:
        return None
    m = re.search(r"/pages/(\d+)", url) or re.search(r"[?&]pageId=(\d+)", url)
    if m:
        return m.group(1)
    u = url.strip()
    return u if u.isdigit() else None

CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs", ".cts", ".mts",
            ".go", ".java", ".rb", ".cs", ".php", ".rs", ".kt", ".kts", ".swift",
            ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".scala", ".m", ".mm",
            ".sql", ".vue", ".svelte", ".astro", ".sh", ".bash", ".dart", ".ex",
            ".exs", ".clj", ".cljs", ".groovy", ".gradle", ".lua", ".pl", ".pm",
            ".r", ".jl", ".erl", ".hs", ".fs", ".vb"}
SKIP_DIRS = {"node_modules", "vendor", "dist", "build", ".git", "__pycache__", ".next",
             ".venv", "venv", "target", ".idea", "coverage", "out", ".cache",
             "bin", "obj", ".nuxt", ".svelte-kit"}


# How many source files of a repository the code index reads. It was 400, which on a
# real Flutter + Cloud Functions repo (3,400 code files) stopped before the app's lib/
# folder, so most of the product was never looked at. Embedding is local and free;
# what costs money is the model's review, which is bounded separately (see
# coverage.MAX_WINDOWS).
MAX_SOURCE_FILES = int(os.getenv("MINDMAP_MAX_FILES", "5000"))


# Source files are read WHOLE up to this size. Every file used to be cut at 40 KB and any
# file over 240 KB was dropped as "huge generated", which on a real Firebase + Flutter repo
# hid 18% of the implementation code: the back half of 190 files (webhooks, billing, email sending) and a
# 248 KB backend module with 14 endpoints. Code the index never holds reads as "uncovered"
# in the Mind Map and cannot be found for API tests. This cap only guards memory against a
# pathological file; generated and minified files are recognised by what they are.
MAX_SOURCE_FILE_BYTES = int(os.getenv("MINDMAP_MAX_FILE_KB", "1024")) * 1024
# ... and the whole repository's source text up to this much. With files read whole the
# worst case grew from 5,000 x 40 KB to 5,000 x 1 MB, and the worker keeps every repo's text
# for the contract check, so one monorepo with vendored sources could exhaust memory. A real
# 3,600-file app is about 45 MB. Reading stops at the budget and the stats say so.
MAX_SOURCE_TOTAL_BYTES = int(os.getenv("MINDMAP_MAX_TOTAL_MB", "500")) * 1024 * 1024
# Files up to the old cut are kept as before; only larger ones are checked for being
# generated or minified, so nothing that was indexed in full before is dropped now.
GENERATED_CHECK_FROM_BYTES = 40_000

_GENERATED_PATH_RE = re.compile(
    r"\.min\.[cm]?js$|[.-]bundle\.[cm]?js$|\.chunk\.[cm]?js$|"
    r"\.(g|freezed|gr|mocks|pb|pbenum|pbjson|pbserver)\.dart$|"
    r"\.pb\.go$|_pb2(_grpc)?\.py$|\.generated\.\w+$", re.IGNORECASE)
# Markers code generators write, not phrases people use: a hand-written file that says "do
# not edit for new work" is still hand-written (a real legacy folder said exactly that).
_GENERATED_HEADER_RE = re.compile(
    r"@generated\b|"
    r"\bcode generated\b[^\n]*\bdo not edit\b|"                   # Go, protoc, sqlc ...
    r"\bgenerated code\b[^\n]*\bdo not modify\b|"                 # Dart build_runner
    r"\bthis file (?:is|was|has been) (?:automatically |auto-)?generated\b|"
    r"\bauto-?generated (?:file|code)\b|"
    r"^[ \t]*(?://|#|/?\*+)[ \t]*generated by [\w@./-]+", re.IGNORECASE | re.MULTILINE)


def generated_reason(path: str, text: str) -> str | None:
    """Why a large source file is generated or minified (and so cannot be evidence that a
    requirement is implemented), or None for hand-written code."""
    if _GENERATED_PATH_RE.search(path or ""):
        return "generated file name"
    if _GENERATED_HEADER_RE.search((text or "")[:1500]):
        return "generated-file header"
    lines = (text or "").split("\n")
    longest = max((len(line) for line in lines), default=0)
    if longest > 5000 and len(text) / max(1, len(lines)) > 300:
        return "minified (very long lines)"
    return None


def source_files_from_tar(data: bytes, max_files=None, max_bytes=None, return_stats=False,
                          max_total_bytes=None):
    """Return [(relative_path, text)] of source files from a GitHub tarball, each file whole.

    A file larger than `max_bytes` (MAX_SOURCE_FILE_BYTES) is skipped, and so is a file over
    GENERATED_CHECK_FROM_BYTES that is generated or minified; both are listed in the stats.
    Reading stops once the files kept add up to `max_total_bytes` (MAX_SOURCE_TOTAL_BYTES);
    the stats then carry `total_capped_at_bytes`.
    With return_stats=True, also returns a diagnostics dict so callers can explain an
    empty result (total files seen, extension histogram, sample paths)."""
    max_files = MAX_SOURCE_FILES if max_files is None else max_files
    max_bytes = MAX_SOURCE_FILE_BYTES if max_bytes is None else max_bytes
    max_total = MAX_SOURCE_TOTAL_BYTES if max_total_bytes is None else max_total_bytes
    out = []
    kept_bytes, total_capped = 0, False
    total_files = 0
    ext_counts = {}
    sample = []
    too_large, generated = [], []
    with tarfile.open(fileobj=size_limits.as_fileobj(data), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            total_files += 1
            parts = m.name.split("/", 1)          # strip the <owner>-<repo>-<sha>/ prefix
            rel = parts[1] if len(parts) > 1 else m.name
            if len(sample) < 10 and rel:
                sample.append(rel)
            if not rel or any(seg in SKIP_DIRS for seg in rel.split("/")):
                continue
            ext = os.path.splitext(rel)[1].lower() or "(none)"
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
            if ext not in CODE_EXT:
                continue
            if m.size > max_bytes:
                too_large.append({"path": rel, "bytes": m.size})
                continue
            if kept_bytes + m.size > max_total:
                total_capped = True
                break
            f = tf.extractfile(m)
            if not f:
                continue
            try:
                txt = f.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                continue
            if m.size > GENERATED_CHECK_FROM_BYTES:
                why = generated_reason(rel, txt)
                if why:
                    generated.append({"path": rel, "bytes": m.size, "reason": why})
                    continue
            out.append((rel, txt))
            kept_bytes += m.size
            if len(out) >= max_files:
                break
    if return_stats:
        top_ext = sorted(ext_counts.items(), key=lambda x: -x[1])[:12]
        return out, {"total_files": total_files, "top_ext": top_ext, "sample": sample,
                     "capped_at": max_files if len(out) >= max_files else None,
                     "total_capped_at_bytes": max_total if total_capped else None,
                     "skipped_too_large": too_large[:20], "skipped_too_large_count": len(too_large),
                     "skipped_generated": generated[:20], "skipped_generated_count": len(generated)}
    return out


SUPPORTED_DOC_FORMATS = "PDF, DOCX, Markdown, and plain text"


class UnsupportedDocumentError(ValueError):
    """Raised when an upload is binary (or otherwise not a supported text format)."""


_ZIP_MAGICS = (bytes([0x50, 0x4B, 0x03, 0x04]), bytes([0x50, 0x4B, 0x05, 0x06]), bytes([0x50, 0x4B, 0x07, 0x08]))
_OLE_MAGIC = bytes([0xD0, 0xCF, 0x11, 0xE0])
_PDF_MAGIC = b"%PDF"


def _guess_binary_kind(data: bytes) -> str | None:
    """Best-effort name for a few common office/binary containers."""
    if data.startswith(_ZIP_MAGICS):
        return "Office Open XML / ZIP archive (e.g. .xlsx, .pptx, .odt)"
    if data.startswith(_OLE_MAGIC):
        return "legacy OLE document (e.g. .doc, .xls)"
    if data.startswith(_PDF_MAGIC):
        return "PDF"
    return None


def extract_text(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        return _pdf(data)
    if name.endswith(".docx"):
        return _docx(data)
    # md / txt / other text-like uploads. Sniff known binary containers
    # first: ZIP/OLE magic is valid UTF-8, so a strict decode alone would
    # still accept .xlsx / .doc and turn them into garbage later.
    kind = _guess_binary_kind(data)
    if kind:
        raise UnsupportedDocumentError(
            f"Unsupported file format for {filename or 'upload'}. Detected {kind}. "
            f"Supported formats: {SUPPORTED_DOC_FORMATS}."
        )
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedDocumentError(
            f"Unsupported file format for {filename or 'upload'}. "
            f"Supported formats: {SUPPORTED_DOC_FORMATS}."
        ) from exc


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001
            pass
    return "\n".join(parts).strip()


def _docx(data: bytes) -> str:
    import docx
    try:
        size_limits.check_zip_container(data)
    except size_limits.LimitExceeded as exc:
        raise UnsupportedDocumentError(f"Document rejected: {exc}.") from exc
    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    # include table cells too
    for t in d.tables:
        for row in t.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts).strip()


def chunk(text: str, max_chars: int = 1200, overlap: int = 150) -> list[str]:
    """Coarse chunking for embedding the source doc (used for feature-level RAG)."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    chunks, i = [], 0
    while i < len(text):
        chunks.append(text[i:i + max_chars])
        i += max_chars - overlap
    return chunks


def extract_api_endpoints(raw_text: str) -> str | None:
    if not raw_text or len(raw_text) < 10:
        return None
    
    import re
    found = set()
    lines = raw_text.split('\n')
    
    # Pattern 1: explicit METHOD /path
    explicit_regex = re.compile(r'\b(GET|POST|PUT|PATCH|DELETE)\s+([^\s"\'\>\|]*\/[^\s"\'\>\|]*)', re.IGNORECASE)
    
    # Pattern 3: YAML/OpenAPI style
    yaml_path_regex = re.compile(r'^(\s{0,4})(\/[A-Za-z0-9\-._~:/?#\[\]@!$&\'()*+,;=%{}]{2,}):\s*$')
    yaml_method_regex = re.compile(r'^\s{2,8}(get|post|put|patch|delete):\s*$', re.IGNORECASE)
    
    pending_yaml_path = None
    pending_yaml_indent = 0

    def has_unbalanced_curly_braces(path: str) -> bool:
        has_open = '{' in path
        has_close = '}' in path
        if has_open != has_close:
            return True
        if not has_open:
            return False
        return bool(re.search(r'\{[^}]*$', path) or re.search(r'^[^{]*\}', path))

    for line in lines:
        trimmed = line.strip()
        
        # YAML path match
        yaml_match = yaml_path_regex.match(line)
        if yaml_match:
            pending_yaml_path = yaml_match.group(2)
            pending_yaml_indent = len(yaml_match.group(1))
            continue
            
        # YAML method match
        if pending_yaml_path:
            yaml_method_match = yaml_method_regex.match(line)
            if yaml_method_match:
                method = yaml_method_match.group(1).upper()
                if not has_unbalanced_curly_braces(pending_yaml_path):
                    found.add(f"{method} {pending_yaml_path}")
            elif trimmed and not trimmed.startswith('#'):
                # nested keys of an operation (summary, responses, ...) keep the path open
                if len(line) - len(line.lstrip()) <= pending_yaml_indent:
                    pending_yaml_path = None
                
        # Regex search for explicit ones
        for match in explicit_regex.finditer(line):
            method = match.group(1).upper()
            path = match.group(2)
            # clean up path trailing characters like braces or commas or quotes
            path = re.sub(r'[\.,;:\"\'\)>\]]+$', '', path)
            if not has_unbalanced_curly_braces(path):
                found.add(f"{method} {path}")
                
    if found:
        return "\n".join(sorted(found))
    return None
