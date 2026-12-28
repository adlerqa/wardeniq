"""Refresh a feature's Jira tickets: read them again and say what changed since the version
was built.

A feature built from Jira keeps each ticket as its own `### Jira: KEY (Type) — Summary`
section in its text (see jira.issue_to_text). Reading the same keys again (an epic brings
every ticket under it as Jira has it now) and comparing section by section tells which
tickets were added to the epic, which changed and which are gone. Only what the tickets ask
for counts as a change: a new status, priority, label or link is not a new requirement, so
it does not make a new version.
"""
from __future__ import annotations

import re

_HEAD = re.compile(r"^### Jira: ([A-Z][A-Z0-9_]*-\d+) \(([^)]*)\) — (.*)$")
_SECTION_SPLIT = re.compile(r"(?m)^(?=### (?:Jira:|Document:|Pasted requirement))")
# The line under the heading: "Status: Done  Priority: High  Labels: ...  Components: ...".
_META = re.compile(r"^(?:Status|Priority|Labels|Components): ")


def split_sections(text: str) -> list[str]:
    """The feature text cut at the headings the feature builder writes, in order."""
    return [p.strip() for p in _SECTION_SPLIT.split(text or "") if p.strip()]


def ticket_key(section: str) -> str | None:
    m = _HEAD.match(section.splitlines()[0]) if section else None
    return m.group(1) if m else None


def ticket_summary(section: str) -> str:
    m = _HEAD.match(section.splitlines()[0]) if section else None
    return m.group(3).strip() if m else ""


def requirement_text(section: str) -> str:
    """What a ticket asks for: its summary, description, acceptance criteria and comments,
    whitespace-normalised. Status, priority, labels, components and links are left out."""
    lines = section.splitlines()
    head = ticket_summary(section)
    body = [ln for ln in lines[1:] if not _META.match(ln) and not ln.startswith("Linked: ")]
    return " ".join((head + "\n" + "\n".join(body)).split())


def has_comments(text: str) -> bool:
    """Whether the version was read with ticket comments (so the refresh reads them too)."""
    return any("\nComments:\n" in s for s in split_sections(text) if ticket_key(s))


def ticket_changes(prev_text: str, fresh: list[tuple[str, str]]) -> dict:
    """Compare the tickets in `prev_text` with `fresh` ([(key, section)] as read now).
    Returns {"added": [...], "changed": [...], "removed": [...], "unchanged": n}, each item
    {"key", "summary"}, in Jira's order for added/changed and the old order for removed."""
    before = {ticket_key(s): s for s in split_sections(prev_text) if ticket_key(s)}
    now = dict(fresh)
    added, changed = [], []
    unchanged = 0
    for key, section in fresh:
        old = before.get(key)
        item = {"key": key, "summary": ticket_summary(section)}
        if old is None:
            added.append(item)
        elif requirement_text(old) != requirement_text(section):
            changed.append(item)
        else:
            unchanged += 1
    removed = [{"key": k, "summary": ticket_summary(s)} for k, s in before.items() if k not in now]
    return {"added": added, "changed": changed, "removed": removed, "unchanged": unchanged}


def has_changes(changes: dict) -> bool:
    return bool(changes.get("added") or changes.get("changed") or changes.get("removed"))


def rebuild(prev_text: str, prev_sources: list, fresh: list[tuple[str, str]]) -> tuple[list, list]:
    """The parts and sources of the refreshed version: every section that is not a Jira
    ticket (documents, Confluence, Figma, pasted text) kept as it was, in its old order, then
    the tickets as read now. Returns (parts, sources)."""
    parts = [s for s in split_sections(prev_text) if not ticket_key(s)]
    sources = [s for s in (prev_sources or []) if not str(s).startswith("jira:")]
    parts += [section for _, section in fresh]
    sources += [f"jira:{key}" for key, _ in fresh]
    return parts, sources
