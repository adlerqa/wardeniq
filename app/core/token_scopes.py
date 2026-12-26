"""Scopes for API tokens: specific admin-only operations an admin can grant a token.

An API token keeps its viewer/editor role for everything else. A scope unlocks a fixed
list of admin-only routes and nothing more, so an integration gets exactly what it
needs: a token that can add repos cannot change settings or mint tokens.

Never grantable to a token: user management, database configuration and migration.
Those stay with a signed-in admin.
"""
import re

_W = ("POST", "PUT", "PATCH", "DELETE")


def _rx(pattern):
    return re.compile(pattern)


# scope -> (label, description, [(methods, path regex)])
TOKEN_SCOPES = {
    "settings:read": (
        "Read configuration",
        "Read the configuration (keys show only whether they are set, never their value) "
        "and the database status.",
        [(("GET",), _rx(r"^/api/settings$")),
         (("GET",), _rx(r"^/api/db-status$"))],
    ),
    "settings:write": (
        "Change configuration and keys",
        "Change the configuration, including the model, Jira, email, storage and Figma "
        "keys, and test those connections. Includes reading the configuration.",
        [(("GET",), _rx(r"^/api/settings$")),
         (("GET",), _rx(r"^/api/db-status$")),
         (("PUT",), _rx(r"^/api/settings$")),
         (("POST",), _rx(r"^/api/(?:llm|jira|smtp)/test$")),
         (("POST",), _rx(r"^/api/settings/s3/test$")),
         (("POST",), _rx(r"^/api/embedding/switch$"))],
    ),
    "tokens:write": (
        "Manage API tokens",
        "List, create and revoke API tokens. A token can only create tokens with its own "
        "role, scopes and projects or fewer, and only revoke tokens it created.",
        [(("GET", "POST"), _rx(r"^/api/api-tokens$")),
         (("DELETE",), _rx(r"^/api/api-tokens/[^/]+$"))],
    ),
    "repos:write": (
        "Manage repos and Git tokens",
        "Connect, configure and remove repositories, and set or clear a project's GitHub "
        "or GitLab token.",
        [(_W, _rx(r"^/api/projects/[^/]+/(?:github|gitlab)/pat$")),
         (_W, _rx(r"^/api/projects/[^/]+/repos$")),
         (("DELETE",), _rx(r"^/api/repos/[^/]+$")),
         (("POST",), _rx(r"^/api/repos/[^/]+/(?:watch|contains-tests|kind)$"))],
    ),
    "projects:delete": (
        "Delete projects",
        "Delete whole projects, with their features, repos and coverage.",
        [(("DELETE",), _rx(r"^/api/projects/[^/]+$"))],
    ),
    "content:delete": (
        "Delete features and test cases",
        "Delete features, test cases, shared steps, test cycles and cycle templates.",
        [(("DELETE",), _rx(r"^/api/features/[^/]+$")),
         (("DELETE",), _rx(r"^/api/test-cases/[^/]+$")),
         (("DELETE",), _rx(r"^/api/features/[^/]+/test-cases/[^/]+$")),
         (("DELETE",), _rx(r"^/api/steps/[^/]+$")),
         (("DELETE",), _rx(r"^/api/test-cycles/[^/]+$")),
         (("DELETE",), _rx(r"^/api/test-cycles/[^/]+/items/[^/]+$")),
         (("DELETE",), _rx(r"^/api/cycle-templates/[^/]+$"))],
    ),
    "analysis:run": (
        "Run code analysis",
        "Start the Mind Map code analysis, commit/PR analysis and ticket branch checks. These call the model "
        "and can cost money.",
        [(("POST",), _rx(r"^/api/(?:code-analysis|analyze|analyze-pr)$")),
         (("POST",), _rx(r"^/api/features/[^/]+/ticket-branches$"))],
    ),
    "audit:read": (
        "Read the audit log",
        "Read the audit log.",
        [(("GET",), _rx(r"^/api/audit-logs$"))],
    ),
}

# Scopes that let a token change something: such a token must expire.
WRITE_SCOPES = {s for s, (_l, _d, rules) in TOKEN_SCOPES.items()
                if any(m != "GET" for methods, _r in rules for m in methods)}
# Scopes over the whole instance rather than one project (global settings, the audit
# log of every project): only a token with access to all projects may hold them.
INSTANCE_SCOPES = {"settings:read", "settings:write", "audit:read"}
MAX_SCOPED_TOKEN_DAYS = 365
DEFAULT_SCOPED_TOKEN_DAYS = 90


def clean_scopes(scopes) -> list:
    """The known scopes among `scopes`, in a stable order; unknown names raise."""
    out = []
    for s in scopes or []:
        s = str(s or "").strip()
        if not s:
            continue
        if s not in TOKEN_SCOPES:
            raise ValueError(f"unknown scope: {s}")
        if s not in out:
            out.append(s)
    return sorted(out)


def scope_allows(principal, method: str, path: str):
    """The scope of this token principal that permits `method path`, or None.
    Only API-token principals carry scopes; a signed-in person never does."""
    if not principal or not principal.get("is_service_account"):
        return None
    all_projects = principal.get("all_projects", True)
    for s in principal.get("scopes") or []:
        rule = TOKEN_SCOPES.get(s)
        if not rule or (s in INSTANCE_SCOPES and not all_projects):
            continue
        for methods, rx in rule[2]:
            if method in methods and rx.match(path):
                return s
    return None


def scope_catalog() -> list:
    """For the UI and API docs: [{scope, label, description, writes}]."""
    return [{"scope": s, "label": label, "description": d, "writes": s in WRITE_SCOPES,
             "all_projects_only": s in INSTANCE_SCOPES}
            for s, (label, d, _r) in TOKEN_SCOPES.items()]
