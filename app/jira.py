"""Minimal Jira Cloud REST client (email + API token basic auth)."""
import base64
import random
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx

MAX_ISSUES = 500   # per epic, so one huge epic can't flood a generation run
MAX_SPACE_PAGES = 20   # 250 spaces each
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")


def adf_to_text(node, depth=0):
    """Plain text from a Jira ADF document, keeping headings, lists, tables and code
    blocks (the structure test cases lean on). Unknown nodes just yield their children."""
    if not node:
        return ""
    if isinstance(node, str):
        return node
    kind, kids = node.get("type"), node.get("content") or []
    attrs = node.get("attrs") or {}
    if kind == "text":
        text = node.get("text", "")
        for mark in node.get("marks") or []:
            if mark.get("type") == "link":
                text += f" ({mark['attrs']['href']})"
        return text
    if kind == "hardBreak":
        return "\n"
    if kind == "mention":
        return attrs.get("text") or "@user"
    if kind == "inlineCard":
        return attrs.get("url", "")
    if kind in ("media", "mediaSingle", "mediaGroup", "mediaInline"):
        return "[attachment]"
    inner = "".join(adf_to_text(k, depth) for k in kids)
    if kind == "heading":
        return "#" * attrs.get("level", 1) + " " + inner + "\n"
    if kind == "paragraph":
        return inner + "\n"
    if kind == "codeBlock":
        return f"```\n{inner}\n```\n"
    if kind in ("bulletList", "orderedList"):
        lines = []
        for n, item in enumerate(kids, 1):
            mark = f"{n}." if kind == "orderedList" else "-"
            body = adf_to_text({"content": item.get("content")}, depth + 1).strip("\n")
            lines.append("  " * depth + f"{mark} {body}")
        return "\n".join(lines) + "\n"
    if kind == "tableRow":
        cells = [adf_to_text(c, depth).strip().replace("\n", " ") for c in kids]
        return " | ".join(cells) + "\n"
    return inner


def _brief(issue):
    f = issue.get("fields") or {}
    parent = f.get("parent") or {}
    return {"key": issue.get("key"),
            "summary": f.get("summary") or issue.get("key") or "",
            "issue_type": (f.get("issuetype") or {}).get("name") or "",
            "parent_key": parent.get("key") or "",
            "parent_summary": (parent.get("fields") or {}).get("summary") or ""}


def _is_epic(issue):
    kind = (issue.get("fields") or {}).get("issuetype") or {}
    return kind.get("hierarchyLevel") == 1 or kind.get("name") == "Epic"


def issue_to_text(issue, ac_field=None):
    """One ticket as a `### Jira: KEY ...` section, laid out like our other sources."""
    f = issue.get("fields") or {}
    kind = (f.get("issuetype") or {}).get("name", "Issue")
    lines = [f"### Jira: {issue['key']} ({kind}) — {f.get('summary', '')}"]
    meta = {"Status": (f.get("status") or {}).get("name"),
            "Priority": (f.get("priority") or {}).get("name"),
            "Labels": ", ".join(f.get("labels") or []),
            "Components": ", ".join(c["name"] for c in f.get("components") or [])}
    lines.append("  ".join(f"{k}: {v}" for k, v in meta.items() if v))
    desc = adf_to_text(f.get("description")).strip()
    if desc:
        lines.append("Description:\n" + desc)
    ac = adf_to_text(f.get(ac_field)).strip() if ac_field else ""
    if ac:
        lines.append("Acceptance criteria:\n" + ac)
    for link in f.get("issuelinks") or []:
        other = link.get("outwardIssue") or link.get("inwardIssue") or {}
        way = link["type"]["outward"] if "outwardIssue" in link else link["type"]["inward"]
        lines.append(f"Linked: {way} {other.get('key')} — {(other.get('fields') or {}).get('summary', '')}")
    comments = (f.get("comment") or {}).get("comments") or []
    if comments:
        lines.append("Comments:\n" + "\n".join(
            f"- {(c.get('author') or {}).get('displayName', 'someone')}: {adf_to_text(c['body']).strip()}"
            for c in comments))
    return "\n".join(lines)


class Jira:
    def __init__(self, base_url: str, email: str, token: str):
        self.base = (base_url or "").strip().rstrip("/")
        self.email = (email or "").strip()
        self.token = (token or "").strip()

    def ok(self) -> bool:
        return bool(self.base and self.email and self.token)

    def _headers(self):
        raw = f"{self.email}:{self.token}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode(),
                "Accept": "application/json", "Content-Type": "application/json"}

    def _get(self, path, params=None):
        """GET with a few retries when Jira rate-limits us (HTTP 429)."""
        for attempt in range(4):
            r = httpx.get(f"{self.base}{path}", headers=self._headers(), params=params, timeout=20.0)
            if r.status_code != 429 or attempt == 3:
                break
            time.sleep(float(r.headers.get("Retry-After") or 2 ** attempt) + random.random())
        r.raise_for_status()
        return r.json()

    def myself(self):
        r = httpx.get(f"{self.base}/rest/api/2/myself", headers=self._headers(), timeout=20.0)
        r.raise_for_status()
        return r.json()

    def get_issue(self, key):
        r = httpx.get(f"{self.base}/rest/api/2/issue/{key}", headers=self._headers(), timeout=20.0)
        r.raise_for_status()
        return r.json()

    def add_comment(self, key, body_text):
        r = httpx.post(f"{self.base}/rest/api/2/issue/{key}/comment",
                       headers=self._headers(), json={"body": body_text}, timeout=20.0)
        r.raise_for_status()
        return r.json()

    def list_projects(self, query=""):
        params = {"maxResults": 50, "orderBy": "name"}
        if query:
            params["query"] = query
        r = httpx.get(f"{self.base}/rest/api/3/project/search",
                      headers=self._headers(), params=params, timeout=20.0)
        r.raise_for_status()
        data = r.json() or {}
        return [{"key": p.get("key"), "name": p.get("name")} for p in (data.get("values") or [])]

    def list_project_issues(self, project_key: str, epics_only: bool = False):
        jql = f'project = "{project_key}"'
        if epics_only:
            jql += ' AND issuetype = Epic'
        jql += ' ORDER BY updated DESC'
        fields = "summary,issuetype,parent"
        r = httpx.get(
            f"{self.base}/rest/api/3/search/jql",
            headers=self._headers(),
            params={"jql": jql, "maxResults": 100, "fields": fields},
            timeout=20.0,
        )
        r.raise_for_status()
        data = r.json() or {}
        return [_brief(issue) for issue in (data.get("issues") or [])]

    def list_pickable_tickets(self, project_key, limit=300):
        """The project's epics, stories, tasks and bugs (not sub-tasks: they come with their
        story), newest first, for the ticket picker."""
        jql = f'project = "{project_key}" AND issuetype not in subTaskIssueTypes() ORDER BY updated DESC'
        return [_brief(i) for i in self.search(jql, "summary,issuetype,parent", limit)]

    def search(self, jql, fields, limit=MAX_ISSUES):
        """Every issue matching `jql`. The v3 search is token-paged (not offset-paged)
        and returns only ids unless `fields` is given."""
        issues, token = [], None
        while len(issues) < limit:
            params = {"jql": jql, "fields": fields, "maxResults": 100}
            if token:
                params["nextPageToken"] = token
            data = self._get("/rest/api/3/search/jql", params)
            issues += data.get("issues") or []
            token = data.get("nextPageToken")
            if not token:
                break
        return issues[:limit]

    def acceptance_field(self):
        """Id of the site's custom 'Acceptance Criteria' field (it differs per site)."""
        for f in self._get("/rest/api/3/field"):
            if f.get("custom") and "acceptance criteria" in (f.get("name") or "").lower():
                return f["id"]
        return None

    def _children_of(self, epics, fields):
        """The stories, tasks and bugs under the given epics. Newer projects link them
        with `parent`, older ones with "Epic Link"."""
        for field in ("parent", '"Epic Link"'):
            try:
                children = self.search(f"{field} in ({','.join(epics)})", fields)
            except httpx.HTTPStatusError as e:
                if e.response.status_code != 400:
                    raise
                continue
            if children:
                return children
        return []

    def epic_children(self, keys):
        """{epic key: [child keys]} for each of `keys` that is an epic: its stories, tasks
        and bugs, then their sub-tasks. Keys that are not epics are left out."""
        keys = [k for k in dict.fromkeys(str(k).strip().upper() for k in keys) if KEY_RE.match(k)]
        if not keys:
            return {}
        fields = "issuetype,parent"
        epics = [i["key"] for i in self.search(f"key in ({','.join(keys)})", fields) if _is_epic(i)]
        out = {}
        for epic in epics:
            children = [i["key"] for i in self._children_of([epic], fields)]
            subs = []
            for i in range(0, len(children), 50):
                subs += [s["key"] for s in self.search(
                    f"parent in ({','.join(children[i:i + 50])})", fields)]
            out[epic] = list(dict.fromkeys(children + subs))[:MAX_ISSUES]
        return out

    def collect_tickets(self, keys, comments=False):
        """The picked tickets as [(key, text)], in the order picked. An epic brings its
        stories, tasks and bugs, and any ticket brings its sub-tasks."""
        keys = list(dict.fromkeys(keys))
        for key in keys:
            if not KEY_RE.match(key):
                raise ValueError(f"not a Jira issue key: {key!r}")
        ac = self.acceptance_field()
        fields = "summary,description,issuetype,status,priority,labels,components,issuelinks"
        fields += f",{ac}" if ac else ""
        fields += ",comment" if comments else ""
        picked = {i["key"]: i for i in self.search(f"key in ({','.join(keys)})", fields)}
        issues = [picked[k] for k in keys if k in picked]
        epics = [i["key"] for i in issues if _is_epic(i)]
        issues += self._children_of(epics, fields) if epics else []
        parents = [i["key"] for i in issues if i["key"] not in epics]   # one level of sub-tasks
        for i in range(0, len(parents), 50):
            issues += self.search(f"parent in ({','.join(parents[i:i + 50])})", fields)
        unique = {}
        for issue in issues:   # a ticket reached twice (picked, and under a picked epic) is read once
            unique.setdefault(issue["key"], issue)
        return [(key, issue_to_text(i, ac)) for key, i in list(unique.items())[:MAX_ISSUES]]

    def get_confluence_page(self, page_id):
        """Fetch a Confluence page's storage-format body. Returns {id, title, html}."""
        r = httpx.get(f"{self.base}/wiki/rest/api/content/{page_id}",
                      headers=self._headers(), params={"expand": "body.storage"}, timeout=20.0)
        r.raise_for_status()
        d = r.json() or {}
        return {"id": d.get("id"), "title": d.get("title"),
                "html": ((d.get("body") or {}).get("storage") or {}).get("value") or ""}

    def get_confluence_children(self, page_id, limit=25):
        """Direct child pages of a Confluence page (the 'sublinks')."""
        r = httpx.get(f"{self.base}/wiki/rest/api/content/{page_id}/child/page",
                      headers=self._headers(), params={"limit": limit}, timeout=20.0)
        r.raise_for_status()
        return [{"id": c.get("id"), "title": c.get("title")}
                for c in ((r.json() or {}).get("results") or [])]

    def list_project_epics(self, project_key: str):
        """Only Epics — used to populate the feature-association dropdown."""
        return self.list_project_issues(project_key, epics_only=True)

    def parent_epic(self, issue_key: str) -> str:
        """Resolve the Epic an issue belongs to (walks the parent chain a few
        levels). Returns the Epic key, or '' if none is found. If the issue
        itself IS an Epic, returns its own key."""
        if not issue_key:
            return ""
        try:
            key = issue_key
            seen = set()
            for _ in range(4):  # guard against parent cycles / deep hierarchies
                if not key or key in seen:
                    break
                seen.add(key)
                issue = self.get_issue(key)
                fields = issue.get("fields") or {}
                itype = ((fields.get("issuetype") or {}).get("name") or "").lower()
                if itype == "epic":
                    return issue.get("key") or key
                parent = fields.get("parent") or {}
                pkey = parent.get("key") or ""
                ptype = ((parent.get("fields") or {}).get("issuetype") or {}).get("name", "").lower()
                if pkey and ptype == "epic":
                    return pkey
                key = pkey
            return ""
        except Exception:  # noqa: BLE001
            return ""

    def list_confluence_spaces(self):
        """Every current space the account can see, team spaces before personal ones.
        Confluence shares the Atlassian Cloud auth and lives under /wiki on the same site.
        Errors propagate: an empty list means there are no visible spaces, nothing else."""
        spaces, cursor = [], None
        for _ in range(MAX_SPACE_PAGES):
            params = {"limit": 250, "status": "current", "sort": "name"}
            if cursor:
                params["cursor"] = cursor
            data = self._get("/wiki/api/v2/spaces", params)
            spaces += data.get("results") or []
            # Only the cursor is taken from the link, so credentials stay on self.base.
            next_link = (data.get("_links") or {}).get("next") or ""
            cursor = (parse_qs(urlsplit(next_link).query).get("cursor") or [None])[0]
            if not cursor:
                break
        spaces.sort(key=lambda s: s.get("type") == "personal")   # stable: keeps name order
        return [{"key": s.get("key"), "name": s.get("name")} for s in spaces]
