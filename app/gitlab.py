"""Minimal GitLab client (PAT auth) — mirrors the GitHub client surface so the
webhook + repo-picker flows look the same to callers."""
import re
import urllib.parse
import httpx

import size_limits

from core.config import GITLAB_BASE_URL

# Host to accept in parse_repo_url(), derived from the configured instance
# (GITLAB_BASE_URL) rather than a literal "gitlab.com" — so a self-hosted
# instance's URLs parse the same way gitlab.com's always have.
_GITLAB_HOST = urllib.parse.urlparse(GITLAB_BASE_URL).netloc or "gitlab.com"
_URL_RE = re.compile(rf"{re.escape(_GITLAB_HOST)}[:/]+([^?#\s]+?)(?:\.git)?(?:[?#]|$)")


_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.+-]{1,255}$")


def validate_project_path(path_with_namespace: str, min_segments: int = 2) -> str:
    """'group/subgroup/project' with plain path segments only (no '.', '..',
    empty segments or control/special characters)."""
    p = str(path_with_namespace or "")
    parts = p.split("/")
    if len(parts) < min_segments or any(
            not _SEGMENT_RE.fullmatch(x) or x in (".", "..") for x in parts):
        raise ValueError(f"invalid GitLab project path: {p!r}")
    return p


def _seg(value) -> str:
    return urllib.parse.quote(str(value), safe="")


def parse_repo_url(url: str):
    """Accept https/ssh/path/with/namespace forms → 'namespace/path' string."""
    url = (url or "").strip().rstrip("/")
    m = _URL_RE.search(url)
    if m:
        project_path = m.group(1).split("/-/", 1)[0]
        return validate_project_path(project_path, min_segments=1)
    if "/" in url and " " not in url:
        return validate_project_path(url.removesuffix(".git"), min_segments=1)
    raise ValueError(f"could not parse GitLab project path: {url!r}")


class GitLab:
    def __init__(self, token: str, api_base: str = f"{GITLAB_BASE_URL}/api/v4"):
        self.token = token
        self.api = api_base.rstrip("/")

    def _headers(self):
        h = {"Accept": "application/json"}
        if self.token:
            h["PRIVATE-TOKEN"] = self.token
        return h

    def _enc(self, path_with_namespace):
        return urllib.parse.quote(validate_project_path(path_with_namespace), safe="")

    def _get(self, path, params=None):
        r = httpx.get(f"{self.api}{path}", headers=self._headers(),
                      params=params, timeout=30.0)
        r.raise_for_status()
        return r.json()

    def _post(self, path, body):
        r = httpx.post(f"{self.api}{path}", headers=self._headers(),
                       json=body, timeout=30.0)
        r.raise_for_status()
        return r.json()

    def me(self):
        return self._get("/user")

    def list_accessible_projects_page(self, page=1, per_page=30):
        params = {"membership": "true", "per_page": per_page, "page": page,
                  "order_by": "last_activity_at", "simple": "true"}
        batch = self._get("/projects", params)
        return [{"full_name": p.get("path_with_namespace"),
                 "name": p.get("name"),
                 "owner": (p.get("namespace") or {}).get("path"),
                 "private": p.get("visibility") != "public",
                 "default_branch": p.get("default_branch"),
                 "html_url": p.get("web_url")} for p in (batch or [])]

    # ---- webhooks ------------------------------------------------------------
    def list_webhooks(self, project_path):
        return self._get(f"/projects/{self._enc(project_path)}/hooks") or []

    def register_mr_webhook(self, project_path, webhook_url, secret):
        body = {"url": webhook_url, "merge_requests_events": True,
                "push_events": False, "token": secret}
        return self._post(f"/projects/{self._enc(project_path)}/hooks", body)

    def delete_webhook(self, project_path, hook_id):
        r = httpx.delete(f"{self.api}/projects/{self._enc(project_path)}/hooks/{_seg(hook_id)}",
                         headers=self._headers(), timeout=30.0)
        if r.status_code not in (200, 204, 404):
            r.raise_for_status()
        return True

    # ---- MR / commits --------------------------------------------------------
    def get_mr(self, project_path, iid):
        return self._get(f"/projects/{self._enc(project_path)}/merge_requests/{_seg(iid)}")

    def get_mr_changes(self, project_path, iid):
        return self._get(f"/projects/{self._enc(project_path)}/merge_requests/{_seg(iid)}/changes")

    def branch_sha(self, project_path, branch):
        return self._get(
            f"/projects/{self._enc(project_path)}/repository/branches/{urllib.parse.quote(branch, safe='')}"
        )["commit"]["id"]

    def list_branches(self, project_path, per_page=100, pages=3):
        out = []
        for page in range(1, pages + 1):
            batch = self._get(
                f"/projects/{self._enc(project_path)}/repository/branches",
                {"per_page": per_page, "page": page},
            )
            if not batch:
                break
            out.extend(b.get("name") for b in batch if b.get("name"))
            if len(batch) < per_page:
                break
        return out

    def get_archive(self, project_path, ref=""):
        params = {"sha": ref} if ref else None
        # Size-capped temporary file object (MAX_REPO_ARCHIVE_MB), not bytes in memory.
        return size_limits.download_capped(
            f"{self.api}/projects/{self._enc(project_path)}/repository/archive.tar.gz",
            headers=self._headers(), params=params, timeout=180.0)

    def list_commits(self, project_path, since_iso, per_page=50, ref="", pages=1):
        commits = []
        for page in range(1, max(1, pages) + 1):
            params = {"since": since_iso, "per_page": per_page, "page": page}
            if ref:
                params["ref_name"] = ref
            batch = self._get(
                f"/projects/{self._enc(project_path)}/repository/commits",
                params,
            ) or []
            commits.extend(batch)
            if len(batch) < per_page:
                break
        out = []
        for c in commits or []:
            out.append({
                "sha": c.get("id"),
                "html_url": c.get("web_url"),
                # The full message, so a ticket key named only in the body is found, and
                # the parents in GitHub's shape, so merge commits can be told apart.
                "commit": {"message": c.get("message") or c.get("title") or ""},
                "parents": [{"sha": p} for p in (c.get("parent_ids") or [])],
            })
        return out

    def compare(self, project_path, base, head, max_files=100):
        """What `head` adds on top of `base` (same shape as GitHub.compare)."""
        enc = self._enc(project_path)
        ahead = self._get(f"/projects/{enc}/repository/compare",
                          {"from": base, "to": head, "straight": "false"}) or {}
        behind = self._get(f"/projects/{enc}/repository/compare",
                           {"from": head, "to": base, "straight": "false"}) or {}
        commits = ahead.get("commits") or []
        files = []
        for f in (ahead.get("diffs") or [])[:max_files]:
            diff = (f.get("diff") or "")[:1500]
            files.append({
                "filename": f.get("new_path") or f.get("old_path") or "",
                "status": ("added" if f.get("new_file") else
                           "removed" if f.get("deleted_file") else
                           "renamed" if f.get("renamed_file") else "modified"),
                "additions": sum(1 for ln in diff.splitlines()
                                 if ln.startswith("+") and not ln.startswith("+++")),
                "deletions": sum(1 for ln in diff.splitlines()
                                 if ln.startswith("-") and not ln.startswith("---")),
                "patch": diff,
            })
        return {"ahead_by": len(commits), "behind_by": len(behind.get("commits") or []),
                "head_sha": (ahead.get("commit") or {}).get("id", ""),
                "commits": [{"sha": c.get("id", ""), "message": c.get("message") or c.get("title") or "",
                             "merge": len(c.get("parent_ids") or []) > 1}
                            for c in reversed(commits)],   # GitLab lists newest first
                "files_truncated": False, "files": files}

    def get_commit(self, project_path, sha, max_files=40, patch_chars=1200):
        data = self._get(
            f"/projects/{self._enc(project_path)}/repository/commits/{urllib.parse.quote(sha, safe='')}/diff"
        )
        files = []
        for f in (data or [])[:max_files]:
            diff = (f.get("diff") or "")[:patch_chars]
            adds = sum(1 for ln in diff.splitlines()
                       if ln.startswith("+") and not ln.startswith("+++"))
            dels = sum(1 for ln in diff.splitlines()
                       if ln.startswith("-") and not ln.startswith("---"))
            status = ("added" if f.get("new_file") else
                      "removed" if f.get("deleted_file") else
                      "renamed" if f.get("renamed_file") else
                      "modified")
            files.append({
                "filename": f.get("new_path") or f.get("old_path") or "",
                "status": status,
                "additions": adds,
                "deletions": dels,
                "patch": diff,
            })
        return files
