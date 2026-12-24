"""The testable statements inside Jira tickets.

A ticket's acceptance criteria, business rules and scope lines are what a tester has to
cover, and they are already written down. Reading them straight from the ticket text gives
the pipeline a checklist that no model had a hand in: cases can be matched against it to
spot gaps and repeats, and every case written for a gap can be held to the exact sentence
it came from.
"""
import re
from decimal import Decimal
from typing import NamedTuple

_TICKET = re.compile(r"^### Jira: ([A-Z][A-Z0-9_]*-\d+) \(([^)]*)\) — (.*)$")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*:?\s*$")
_FIELD = re.compile(r"^(Description|Acceptance criteria|Linked|Comments|Status|Labels):?\s*(.*)$", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")

# Headings whose lines are things to test, and headings whose lines are not.
_TESTABLE = re.compile(r"accept|criteri|rule|requirement|scope|behaviou?r|expected|must", re.I)
_SKIP = re.compile(r"out of scope|risk|question|background|context|depend|note|assum|future|goal", re.I)

MAX_PER_TICKET = 40
MAX_TOTAL = 300
_MIN_CHARS = 15


def _sentences(paragraph: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", paragraph) if len(s.strip()) >= _MIN_CHARS]


def _ticket_lines(section: list[str]) -> list[str]:
    """The statements of one ticket, in order."""
    mode = "plain"            # plain | testable | skip | stop
    bullets, paragraphs, picked = [], [], []
    for line in section:
        if not line.strip():
            continue
        heading = _HEADING.match(line)
        field = _FIELD.match(line)
        if heading:
            name = heading.group(1)
            mode = "skip" if _SKIP.search(name) else "testable" if _TESTABLE.search(name) else "plain"
            continue
        if field and not _BULLET.match(line):
            name = field.group(1).lower()
            if name in ("linked", "comments"):
                mode = "stop"
            elif name == "acceptance criteria":
                mode = "testable"
                if field.group(2):
                    picked.append(field.group(2).strip())
            elif name == "description":
                mode = "plain"
            else:
                mode = "skip"
            continue
        if mode in ("skip", "stop"):
            continue
        bullet = _BULLET.match(line)
        text = bullet.group(1) if bullet else line.strip()
        if mode == "testable":
            picked.append(text)
        elif bullet:
            bullets.append(text)
        else:
            paragraphs.append(text)
    if picked:
        return picked
    # No criteria heading: use the description's own list, else its sentences.
    if bullets:
        return bullets
    return [s for paragraph in paragraphs for s in _sentences(paragraph)]


def criteria(text: str) -> list[dict]:
    """[{"id": "EC-19#2", "key": "EC-19", "text": "..."}] for every ticket in the text."""
    sections, current = [], None
    for line in str(text or "").splitlines():
        match = _TICKET.match(line)
        if match:
            current = (match.group(1), [])
            sections.append(current)
        elif current is not None:
            current[1].append(line)
    found = []
    for key, lines in sections:
        seen = set()
        for statement in _ticket_lines(lines):
            statement = " ".join(statement.split())
            if len(statement) < _MIN_CHARS or statement.lower() in seen:
                continue
            seen.add(statement.lower())
            found.append({"id": f"{key}#{len(seen)}", "key": key, "text": statement})
            if len(seen) >= MAX_PER_TICKET:
                break
    return found[:MAX_TOTAL]


# ---------------------------------------------------------------------------------------
# Matching cases to the criteria. Similarity works on embedding vectors the caller
# supplies, so it is the same under every provider and calls no model of its own.
#
# The cut-offs come from real runs (a cart epic with 52 cases, a checkout epic with 44):
#   0.90  every pair at or above it was one rule written twice; just below, two different
#         rules ("20 lines per cart", "10 units per line") scored 0.89 together.
#   0.80  a case that covers a criterion scored 0.84-0.99 against its sentence; criteria
#         nobody had written a test for scored 0.68-0.79 against the best case.
#   0.70  only a case about something else entirely falls under it.
#   0.80  two cases for the SAME criterion this close were one test written twice (a
#         validation rule restated as an "nfr" case); distinct cases for one criterion
#         were not seen at this level.
# Similarity cannot tell "£49.99" from "£50.00", so a criterion counts as covered only by a
# case that also states its numbers and quoted messages (see `states`).
DUPLICATE = 0.90
SAME_CRITERION = 0.80
COVERED = 0.80
# Closeness in meaning is not enough for a sentence with no numbers to check: "exactly one
# order" sits near "no second order after Back or refresh" in embedding space. A covering case
# must also use at least this share of the sentence's own key words (measured on a real run:
# cases that truly test a sentence share 0.5 or more, the ones that merely sit near it 0.4 or less).
COVERED_WORDS = 0.5
UNRELATED = 0.70

REASON_REPEAT = "repeats-another-case"
REASON_NOT_IN_TICKETS = "not-in-tickets"
REASON_NO_RESULTS = "steps-without-expected-results"

_SUITE_RANK = {"business_tests": 0, "ui_validations": 1, "e2e_tests": 2, "edge_cases": 3, "api_tests": 4}
# What the pipeline writes when a step has no expected result of its own.
FILLER = {"the described observable outcome occurs.", "the behavior is correct.",
          "the expected behavior occurs."}

_NUMBER = re.compile(r"(?<![A-Za-z\d])\d[\d,]*(?:\.\d+)?(?![A-Za-z\d])")
_QUOTED = re.compile(r'"([^"]{3,})"|\u201c([^\u201d]{3,})\u201d')


class Held(NamedTuple):
    """A case already in the version: its embedding, what its steps say, the criterion it was
    matched to, and whether it may count as coverage."""
    vector: list        # title and intent: how close two cases are to each other
    text: str
    criterion: str
    counts: bool
    steps: tuple
    body: list = ()     # title and steps: how close the case is to a sentence it may cover
    words: frozenset = frozenset()  # key words of its title, intent and steps


def _cos(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return dot / norm if norm else 0.0


def case_text(case: dict) -> str:
    """What a case is about: its title and the one-line intent."""
    intent = (case.get("intent") or case.get("description") or case.get("expected_behavior")
              or (case.get("metadata") or {}).get("intent") or "")
    return f"{case.get('title') or ''}. {intent}".strip()


def pairs(steps) -> list[tuple[str, str]]:
    """(action, expected) for stored steps: dicts from the step store, or the 'action -> expected'
    strings of a case brief."""
    out = []
    for step in steps or []:
        if isinstance(step, str):
            action, _, expected = step.partition(" -> ")
        elif isinstance(step, dict):
            action = step.get("action") or step.get("content") or ""
            expected = step.get("expected") or step.get("expectedResult") or ""
        else:
            continue
        out.append((str(action).strip(), str(expected).strip()))
    return out


def step_problem(steps: list[tuple[str, str]]) -> str | None:
    """Why a case's steps are not worth keeping: the last step, which carries the outcome,
    expects nothing in particular, or a step is written twice."""
    if not steps:
        return None
    if steps[-1][1].lower() in FILLER:
        return "its steps never say what to expect"
    if len({(a.lower(), e.lower()) for a, e in steps}) < len(steps):
        return "it repeats a step"
    return None


def _full_text(case: dict, steps: list[tuple[str, str]]) -> str:
    """What the case actually checks: its steps. The title and intent only stand in when it has none."""
    return " ".join(f"{a} {e}" for a, e in steps) or case_text(case)


def _held(case: dict, steps: list[tuple[str, str]], embed, criterion: str, counts: bool) -> Held:
    text = _full_text(case, steps)
    return Held(embed(case_text(case)), text, criterion, counts,
                tuple((a.lower(), e.lower()) for a, e in steps), embed(f"{case.get('title') or ''}. {text}"),
                _words(f"{case_text(case)} {text}"))


_STOP = frozenset(
    "the and for with that this then when given any each than are was were has have not only can "
    "will does into from its who how what which while after before been being more less least most "
    "all per also but may must should".split())


def _words(text: str) -> frozenset:
    """Key words: three letters or more, or an upper-case code such as GB; no filler; plurals and
    -ed/-ing endings trimmed so "refreshing" and "refresh" match."""
    found = set()
    for word in re.findall(r"[A-Za-z]{3,}|\b[A-Z]{2}\b", text):
        word = word.lower()
        if word in _STOP:
            continue
        for suffix in ("ing", "ed", "es", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[:-len(suffix)]
                break
        found.add(word)
    return frozenset(found)


def _uses_words(sentence: str, held: Held) -> bool:
    key = _words(sentence)
    return not key or len(key & held.words) / len(key) >= COVERED_WORDS


def _closeness(vector, held: Held) -> float:
    """How close a sentence is to what a case says, in its title and intent or in its steps."""
    return max(_cos(vector, held.vector), _cos(vector, held.body) if len(held.body) else 0.0)


def _numbers(text: str) -> set[str]:
    return {format(Decimal(n.replace(",", "")).normalize(), "f") for n in _NUMBER.findall(text)}


def _plain(text: str) -> str:
    return " ".join(text.lower().replace("\u2019", "'").replace("'", "").replace('"', "").split())


def states(criterion: str, text: str) -> bool:
    """True when `text` carries every number and every quoted message of `criterion`.
    A <placeholder> inside a quoted message matches any words."""
    if not _numbers(criterion) <= _numbers(text):
        return False
    plain = _plain(text)
    for double, curly in _QUOTED.findall(criterion):
        quote = _plain(double or curly).rstrip(".")
        wanted = ".+?".join(re.escape(part) for part in re.split(r"<[^>]+>", quote))
        if not re.search(wanted, plain):
            return False
    return True


def _signature(text: str):
    return frozenset(_numbers(text)), tuple(_plain(d or c) for d, c in _QUOTED.findall(text))


def _adds_facts(text: str, other: str) -> bool:
    """Does `text` state a number or quoted message that `other` does not? Embeddings cannot
    tell £49.99 from £50.00, so a case that states other values is a different test."""
    numbers, quotes = _signature(text)
    other_numbers, other_quotes = _signature(other)
    return bool(numbers - other_numbers or set(quotes) - set(other_quotes))


def _repeats(mine: Held, held: list[Held]) -> bool:
    """Same steps, or about the same thing without stating anything the other case does not."""
    return any(mine.steps == h.steps
               or (_cos(mine.vector, h.vector) >= DUPLICATE and not _adds_facts(mine.text, h.text))
               for h in held)


def _rank(suite: str, steps: list[tuple[str, str]]) -> tuple:
    """Best first: most steps that say what to expect, then the plainer suites."""
    return (-sum(1 for _, e in steps if e and e.lower() not in FILLER), _SUITE_RANK.get(suite, 9))


def _without_repeats(case: dict, steps: list[dict]) -> list[dict]:
    """The steps with repeats removed; the case is rewritten only when one was there."""
    seen, kept = set(), []
    for step in steps:
        key = (step["action"].lower(), step["expected"].lower())
        if key not in seen:
            seen.add(key)
            kept.append(step)
    if len(kept) < len(steps):
        case["steps"] = [{"content": s["action"], "expectedResult": s["expected"]} for s in kept]
    return kept


def held_cases(suites: dict, carried: list[dict], embed, steps_of) -> list[Held]:
    """Every case the version holds. A carried case is only kept out of coverage when its
    steps are no good (it still stops a copy from being added)."""
    out = [_held(c, pairs(c.get("steps")), embed, (c.get("metadata") or {}).get("criterion") or "",
                 not step_problem(pairs(c.get("steps")))) for c in carried]
    for group in suites.values():
        for case in group:
            out.append(_held(case, [(s["action"], s["expected"]) for s in steps_of(case)], embed,
                             case.get("criterion") or "", True))
    return out


def tidy(suites: dict, units: list[dict], carried: list[dict], embed, steps_of):
    """Drop the cases that are no good or repeat another, label the rest with the criterion
    they test.

    suites   {"business_tests": [case, ...], ...}
    carried  cases this version already holds
    Returns (suites, [(case, reason)], Held of every case now held, vectors of units)."""
    unit_vectors = [embed(unit["text"]) for unit in units]
    held = held_cases({}, carried, embed, steps_of)
    ranked = {(name, i): [(s["action"], s["expected"]) for s in steps_of(case)]
              for name, cases in suites.items() for i, case in enumerate(cases)}
    order = sorted(ranked, key=lambda ni: _rank(ni[0], ranked[ni]))
    kept, rejected = set(), []
    for name, index in order:
        case = suites[name][index]
        steps = [(s["action"], s["expected"]) for s in _without_repeats(case, steps_of(case))]
        if step_problem(steps):
            rejected.append((case, REASON_NO_RESULTS))
            continue
        mine = _held(case, steps, embed, "", True)
        if _repeats(mine, held):
            rejected.append((case, REASON_REPEAT))
            continue
        vector, text = mine.vector, mine.text
        if units:
            scores = [_cos(vector, unit_vector) for unit_vector in unit_vectors]
            # Prefer a criterion whose numbers and messages the case states: a case about
            # "exactly £50.00" must not be filed under the "£49.99" sentence.
            best = max(range(len(units)), key=scores.__getitem__)
            exact = [i for i, unit in enumerate(units)
                     if any(_signature(unit["text"])) and states(unit["text"], text)]
            if exact and scores[max(exact, key=scores.__getitem__)] >= COVERED:
                best = max(exact, key=scores.__getitem__)
            if scores[best] < UNRELATED:
                rejected.append((case, REASON_NOT_IN_TICKETS))
                continue
            criterion = units[best]["text"]
            if any(h.criterion == criterion and _cos(vector, h.vector) >= SAME_CRITERION
                   and not _adds_facts(text, h.text) for h in held):
                rejected.append((case, REASON_REPEAT))
                continue
            case.update(ticket=units[best]["key"], criterion=criterion, trace_score=round(scores[best], 2))
        held.append(mine._replace(criterion=case.get("criterion") or ""))
        kept.add((name, index))
    tidy_suites = {name: [case for index, case in enumerate(cases) if (name, index) in kept]
                   for name, cases in suites.items()}
    return tidy_suites, rejected, held, unit_vectors


def coverage_by_ticket(units: list[dict], open_ids: set) -> list[dict]:
    """[{"key", "lines", "with_test"}] for each ticket, in the order the tickets were read."""
    rows: dict = {}
    for unit in units:
        row = rows.setdefault(unit["key"], {"key": unit["key"], "lines": 0, "with_test": 0})
        row["lines"] += 1
        row["with_test"] += unit["id"] not in open_ids
    return list(rows.values())


def open_criteria(units: list[dict], unit_vectors: list, held: list[Held]) -> list[dict]:
    """The criteria no held case covers: close in meaning AND stating the same numbers and
    messages. A sentence that an epic and its story both state is asked for once."""
    gaps, seen = [], []
    for unit, vector in zip(units, unit_vectors):
        if any(h.counts and _closeness(vector, h) >= COVERED and states(unit["text"], h.text)
               and _uses_words(unit["text"], h) for h in held):
            continue
        signature = _signature(unit["text"])
        if any(_cos(vector, v) >= DUPLICATE and signature == sig for v, sig in seen):
            continue
        gaps.append(unit)
        seen.append((vector, signature))
    return gaps


def _claimed_numbers(case: dict, steps: list[tuple[str, str]]) -> set[str]:
    """Numbers a case asserts: in its title, intent and expected results. What a tester types
    (a step's action, such as 81 characters to probe a limit of 80) asserts nothing."""
    return _numbers(" ".join([case_text(case), *(e for _, e in steps)]))


def accept_gap_cases(raw_cases: list, gaps: list[dict], held: list[Held], embed, steps_of):
    """Keep a case written for a gap only when it is about that criterion, states its numbers
    and messages, asserts no number the sentence lacks, says what to expect, and is not a
    repeat. Returns (cases, criteria still open, [(unit id, why a case was refused)])."""
    open_ids = {gap["id"]: gap for gap in gaps}
    accepted, refused = [], []
    for case in raw_cases:
        if not isinstance(case, dict):
            continue
        unit = open_ids.get(str(case.get("unit")))
        if not unit:
            refused.append((str(case.get("unit")), "not a criterion that is open"))
            continue
        steps = [(s["action"], s["expected"]) for s in _without_repeats(case, steps_of(case))]
        mine = _held(case, steps, embed, unit["text"], True)
        score = _closeness(embed(unit["text"]), mine)
        why = (step_problem(steps)
               or ("asserts a number the sentence lacks" if _claimed_numbers(case, steps) - _numbers(unit["text"]) else None)
               or ("not about the sentence" if score < COVERED or not _uses_words(unit["text"], mine) else None)
               or (None if states(unit["text"], mine.text) else "steps leave out a number or message of the sentence")
               or ("repeats a case already held" if _repeats(mine, held) else None))
        if why:
            refused.append((unit["id"], why))
            continue
        case.update(ticket=unit["key"], criterion=unit["text"], trace_score=round(score, 2))
        held.append(mine)
        accepted.append(case)
        del open_ids[unit["id"]]
    return accepted, list(open_ids.values()), refused
