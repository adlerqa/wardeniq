#!/usr/bin/env python3
"""Print the browser script that adds the 41 golden cases to a wardenIQ feature.

Run the printed script in the wardenIQ page (it is signed in there), so each case is created by
the app's own POST /api/test-cases. The rules are the ones that reproduced, exactly, the golden
cases already imported for the qwen2.5:3b run: priority Medium; type api when a step names an
HTTP verb and a path, otherwise functional; tags golden, the case id and the case's own type;
each step is "action -> expected".

    python scripts/build_golden_import.py FEATURE_ID > golden-import.js
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "eval"))
sys.path.insert(0, str(ROOT))
import ecommerce_code_fixtures as fx  # noqa: E402

VERB_PATH = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\b.*/")


def payloads(feature_id):
    out = []
    for c in fx.CASES:
        steps = []
        for s in c["steps"]:
            action, _, expected = s.partition(" -> ")
            steps.append({"action": action.strip(), "expected": expected.strip()})
        out.append({
            "feature_id": feature_id, "title": c["title"],
            "type": "api" if any(VERB_PATH.search(s) for s in c["steps"]) else "functional",
            "priority": "Medium", "preconditions": "",
            "tags": ["golden", c["id"], c["type"]], "steps": steps,
        })
    return out


def main(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    body = json.dumps(payloads(argv[1]))
    print("""(async () => {
  const cases = %s;
  const made = [];
  for (const c of cases) {
    const r = await fetch('/api/test-cases', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                               body: JSON.stringify(c)});
    if (!r.ok) { return JSON.stringify({stopped_at: made.length, status: r.status, text: (await r.text()).slice(0, 200)}); }
    made.push((await r.json()).display_id);
  }
  return JSON.stringify({created: made.length, first: made[0], last: made[made.length - 1]});
})()""" % body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
