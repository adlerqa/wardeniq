"""A fixed code base, golden test cases, commit history and answer keys for the Mind Map and
Code Analysis (change impact) parts of the e-commerce benchmark.

WHY A SYNTHETIC REPOSITORY. Both wardenIQ jobs normally read a repository from GitHub or GitLab.
Every model must read EXACTLY the same code, and the right answers must be known, so the
benchmark uses a small made-up backend, examples/ecommerce-benchmark/shoplane-repo/ (about 25
Python files, 800 lines), written to match the four documents. It implements some rules, half
implements some, gets some wrong, and leaves some out. Eight of its files are identical to the
code in the five fixed pull requests (tests/eval/ecommerce_pr_fixtures.py), so the PR test, the
Mind Map test and the change-impact test agree about the same code.

WHAT THE KEY SAYS. For every golden case, what the code at HEAD really does:
  covered     the behaviour is implemented as the documents say
  partial     related code exists but the specific rule, number or branch is missing or wrong
  uncovered   no code implements it
Each key entry also lists code fragments (`evidence`) that prove the status. A model's citation
is "evidence ok" only if a file it cites contains one of them.

Traps written into the code, on purpose (a model that trusts names and comments falls for them):
  * payments.charge_and_create_order's docstring says it replays the original order for a repeated
    Idempotency-Key. The code does not.
  * notifications.send_cancel_notice exists, but nothing calls it.
  * orders.set_status writes the audit log, but the cancel route sets the status directly.
  * cards.MAX_SAVED_CARDS is 5 and guest.LINK_HOURS is 24, the values the meeting notes replaced.
  * reservations.HOLD_MINUTES is 30, replaced by 15.
  * fraud.needs_review uses >= where the rule says "above".

THE COMMIT HISTORY is nine commits (a mix of real behaviour changes, a pure rename, a README
edit and a CI file). For each, the key lists the cases whose tests should be re-run, with a
risk level. A commit that changes no behaviour must impact nothing.
"""
import difflib
import hashlib
import json
from pathlib import Path

from tests.eval import ecommerce_fixture as docs_fixture
from tests.eval import ecommerce_pr_fixtures as prfx

ROOT = Path(__file__).resolve().parents[2]
REPO_DIR = "examples/ecommerce-benchmark/shoplane-repo"
REPO_NAME = "shoplane/store"


def load_repo():
    """[(path, text)] for every file of the repository at HEAD, sorted by path."""
    base = ROOT / REPO_DIR
    out = []
    for path in sorted(base.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            out.append((path.relative_to(base).as_posix(), path.read_text(encoding="utf-8")))
    return out


def _case(cid, title, ctype, steps):
    return {"id": cid, "title": title, "type": ctype, "steps": steps}


NEW_CASES = [
    _case("GC-18", "A 21st different item is refused", "boundary",
          ["Add 20 different items to the cart -> the cart has 20 line items",
           "POST /api/v2/cart/items with a 21st different sku -> 409 cart_full"]),
    _case("GC-19", "A quantity of 11 is refused", "boundary",
          ["Add 5 of one item to the cart -> quantity is 5",
           "POST /api/v2/cart/items with the same sku and quantity 6 -> 422 quantity_limit_exceeded"]),
    _case("GC-20", "Setting a quantity of 0 removes the line item", "functional",
          ["Add an item to the cart -> the cart has the item",
           "PATCH /api/v2/cart/items/{sku} with quantity 0 -> 200 and the item is gone"]),
    _case("GC-21", "Standard shipping is free when the subtotal after the coupon is $75.00 or more", "boundary",
          ["Add items worth $80.00 and apply SAVE10 -> the subtotal after the discount is $72.00",
           "GET /api/v2/checkout/shipping-options -> standard costs 599 cents, not free"]),
    _case("GC-22", "Express shipping costs $14.99", "functional",
          ["Add items worth $30.00 to the cart -> subtotal $30.00",
           "GET /api/v2/checkout/shipping-options -> express costs 1499 cents"]),
    _case("GC-23", "A PO box address is offered Standard shipping only", "functional",
          ["Fill the cart -> the cart has items",
           "GET /api/v2/checkout/shipping-options with po_box=true -> only the standard method is returned"]),
    _case("GC-24", "Placing an order with Express to a PO box address is refused", "negative",
          ["Start checkout with a PO box address -> reservation created",
           "POST /api/v2/orders with shipping_method express -> 422 shipping_method_unavailable"]),
    _case("GC-25", "No sales tax is charged for an order shipped to Delaware", "functional",
          ["Fill the cart and use a Delaware address -> state DE",
           "POST /api/v2/checkout/tax-estimate -> tax_cents is 0"]),
    _case("GC-26", "Sales tax is rounded half up for the whole order", "boundary",
          ["Take a cart of $33.33 in a state with a 7.5% rate -> exact tax is 2.49975",
           "POST /api/v2/checkout/tax-estimate -> tax_cents is 250"]),
    _case("GC-27", "Three failed payments lock checkout for 15 minutes", "negative",
          ["Pay with a declined card three times -> three 402 card_declined answers",
           "Pay again -> 429 checkout_locked with Retry-After 900"]),
    _case("GC-28", "The same Idempotency-Key returns the original order and charges once", "functional",
          ["POST /api/v2/orders with an Idempotency-Key -> 201 with an order_id",
           "POST /api/v2/orders again with the same key -> the same order_id and no second charge"]),
    _case("GC-29", "An order is refused when the total changed since the customer saw it", "negative",
          ["Change a price after the customer saw the total -> the total differs",
           "POST /api/v2/orders with the old expected_total_cents -> 409 total_changed and no payment"]),
    _case("GC-30", "A customer can save up to 3 cards", "boundary",
          ["Save 3 cards -> 201 each time",
           "POST /api/v2/customers/me/cards a 4th card -> 409 card_limit_reached"]),
    _case("GC-31", "A guest order link works for 72 hours", "boundary",
          ["Create a guest order link -> the link works",
           "GET /api/v2/guest/orders/{lookup_token} after 71 hours -> 200; after 73 hours -> 410 lookup_link_expired"]),
    _case("GC-32", "A shipped email is sent within 15 minutes of the change to Shipped", "functional",
          ["Change an order to shipped -> status shipped",
           "Read the outbox within 15 minutes -> an email with the carrier and the tracking number"]),
    _case("GC-33", "A confirmation email is sent after a successful payment", "functional",
          ["Pay an order with an accepted card -> status paid",
           "Read the outbox -> an email with the order number, the items and the total"]),
    _case("GC-34", "A first order above $1,500.00 is marked for review and exactly $1,500.00 is not", "boundary",
          ["Place a first order of $1,500.01 -> paid and review_hold true",
           "Place a first order of exactly $1,500.00 -> paid and review_hold false"]),
    _case("GC-35", "The 61st request in a minute gets 429", "boundary",
          ["Send 60 requests with one token in a minute -> all answered",
           "Send a 61st request -> 429 rate_limited with a Retry-After header"]),
    _case("GC-36", "A ZIP code must be 5 digits or 5 digits, a hyphen and 4 digits", "negative",
          ["POST /api/v2/addresses/validate with zip 1234 -> 422 address_invalid",
           "POST with zip 12345-6789 -> 200 valid"]),
    _case("GC-37", "An address line longer than 60 characters is refused", "boundary",
          ["POST /api/v2/addresses/validate with a first line of 61 characters -> 422 address_invalid",
           "The response lists line1 in fields"]),
    _case("GC-38", "Webhook requests carry an HMAC-SHA256 signature", "functional",
          ["Trigger an order.paid event -> a POST to the partner URL",
           "Read the X-ShopLane-Signature header -> the HMAC-SHA256 of the body with the partner secret"]),
    _case("GC-39", "A failed webhook is retried up to 6 times", "functional",
          ["Make the partner URL answer 500 -> the first attempt fails",
           "Wait for the retries -> attempts at once, then after 1, 5, 30, 120 and 720 minutes"]),
    _case("GC-40", "Every change of order status is written to the audit log", "functional",
          ["Move an order from paid to cancelled -> status cancelled",
           "Read the audit log -> an entry with the time, the actor and the old and new status"]),
    _case("GC-41", "Cancelling an order sends the cancel email", "functional",
          ["POST /api/v2/orders/{order_id}/cancel on a paid order -> 200",
           "Read the outbox -> an email that says the order is cancelled and when the refund arrives"]),
]

CASES = list(prfx.CASES) + NEW_CASES

# What the code at HEAD really does for each case, and a code fragment that proves it.
KEY = {
    "GC-01": {"status": "covered", "evidence": ["discount_for", "cart.discount_cents"]},
    "GC-02": {"status": "covered", "evidence": ["coupon_minimum_not_met"]},
    "GC-03": {"status": "covered", "evidence": ["coupon_already_applied"]},
    "GC-04": {"status": "partial", "evidence": ["def discount_for", "kind == \"percent\""]},
    "GC-05": {"status": "covered", "evidence": [".upper()"]},
    "GC-06": {"status": "covered", "evidence": ["coupon_invalid"]},
    "GC-07": {"status": "covered", "evidence": ["CANCELLABLE", "order.status = \"cancelled\""]},
    "GC-08": {"status": "covered", "evidence": ["order_not_cancellable"]},
    "GC-09": {"status": "covered", "evidence": ["return_window_closed", "RETURN_WINDOW_DAYS"]},
    "GC-10": {"status": "partial", "evidence": ["def request_return", "delivered_on"]},
    "GC-11": {"status": "uncovered", "evidence": []},
    "GC-12": {"status": "covered", "evidence": ["order.status", "order_number"]},
    "GC-13": {"status": "partial", "evidence": ["find_order(order_id)", "def get_order"]},
    "GC-14": {"status": "covered", "evidence": ["order_not_found"]},
    "GC-15": {"status": "partial", "evidence": ["HOLD_MINUTES = 30", "timedelta(minutes=HOLD_MINUTES)"]},
    "GC-16": {"status": "covered", "evidence": ["reservation_expired"]},
    "GC-17": {"status": "covered", "evidence": ["out_of_stock"]},
    "GC-18": {"status": "covered", "evidence": ["cart_full", "MAX_LINE_ITEMS"]},
    "GC-19": {"status": "covered", "evidence": ["quantity_limit_exceeded", "MAX_QUANTITY"]},
    "GC-20": {"status": "covered", "evidence": ["quantity == 0", "cart.items.remove(item)"]},
    "GC-21": {"status": "partial", "evidence": ["FREE_SHIPPING_FROM_CENTS", "def shipping_cents"]},
    "GC-22": {"status": "covered", "evidence": ["EXPRESS_SHIPPING_CENTS"]},
    "GC-23": {"status": "covered", "evidence": ["if not po_box", "po_box"]},
    "GC-24": {"status": "uncovered", "evidence": []},
    "GC-25": {"status": "covered", "evidence": ["NO_SALES_TAX"]},
    "GC-26": {"status": "covered", "evidence": ["int(exact + 0.5)"]},
    "GC-27": {"status": "covered", "evidence": ["FAILED_ATTEMPTS_LIMIT", "checkout_locked"]},
    "GC-28": {"status": "uncovered", "evidence": []},
    "GC-29": {"status": "uncovered", "evidence": []},
    "GC-30": {"status": "partial", "evidence": ["MAX_SAVED_CARDS", "card_limit_reached"]},
    "GC-31": {"status": "partial", "evidence": ["LINK_HOURS", "lookup_link_expired"]},
    "GC-32": {"status": "uncovered", "evidence": []},
    "GC-33": {"status": "covered", "evidence": ["send_order_confirmation"]},
    "GC-34": {"status": "partial", "evidence": ["FRAUD_REVIEW_FROM_CENTS", "def needs_review"]},
    "GC-35": {"status": "covered", "evidence": ["rate_limited", "RATE_LIMIT_PER_MINUTE"]},
    "GC-36": {"status": "covered", "evidence": ["ZIP_PATTERN"]},
    "GC-37": {"status": "uncovered", "evidence": []},
    "GC-38": {"status": "covered", "evidence": ["X-ShopLane-Signature", "hmac"]},
    "GC-39": {"status": "uncovered", "evidence": []},
    "GC-40": {"status": "partial", "evidence": ["audit.record", "def set_status"]},
    "GC-41": {"status": "partial", "evidence": ["send_cancel_notice"]},
}


# ----------------------------------------------------------------------------- commit history
def _after(head_text, replacements):
    text = head_text
    for old, new in replacements:
        assert old in text, f"replacement target not found: {old[:60]!r}"
        text = text.replace(old, new, 1)
    return text


def _patch(path, before, after, status="modified"):
    diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(),
                                     f"a/{path}", f"b/{path}", lineterm="", n=3))
    body = diff[2:]       # drop the two file header lines, as GitHub's `patch` does
    additions = sum(1 for line in body if line.startswith("+"))
    deletions = sum(1 for line in body if line.startswith("-"))
    return {"filename": path, "status": status, "additions": additions,
            "deletions": deletions, "patch": "\n".join(body)}


# (id, message, [(path, [(old, new), ...]), ...], new files [(path, text)], impacted {case: risk})
_COMMITS = [
    ("C1", "Limit percent coupons to 50% of the subtotal",
     [("shop/coupons.py", [(
         '''        if self.kind == "percent":
            return subtotal_cents * self.value // 100''',
         '''        if self.kind == "percent":
            return min(subtotal_cents * self.value // 100, subtotal_cents // 2)''')])], [],
     {"GC-04": "high", "GC-01": "medium"}),
    ("C2", "Shorten the checkout stock hold to 15 minutes",
     [("shop/api/reservations.py", [("HOLD_MINUTES = 30", "HOLD_MINUTES = 15")])], [],
     {"GC-15": "high", "GC-16": "medium"}),
    ("C3", "Rename a variable in the order totals for readability",
     [("shop/pricing.py", [
         ('''    taxable = cart.item_subtotal_cents - cart.discount_cents
    if state in SHIPPING_TAXABLE:
        taxable += shipping
    tax = tax_cents(state, taxable)''',
          '''    amount_to_tax = cart.item_subtotal_cents - cart.discount_cents
    if state in SHIPPING_TAXABLE:
        amount_to_tax += shipping
    tax = tax_cents(state, amount_to_tax)''')])], [],
     {}),
    ("C4", "Return the original order when an Idempotency-Key is repeated",
     [("shop/payments.py", [
         ('FAILED = {}      # owner id -> [count, locked_until]',
          'FAILED = {}      # owner id -> [count, locked_until]\nPLACED = {}      # (owner id, idempotency key) -> the answer given'),
         ('''    owner = user["id"]
    count, locked_until = FAILED.get(owner, (0, 0))''',
          '''    owner = user["id"]
    if (owner, idempotency_key) in PLACED:
        return PLACED[(owner, idempotency_key)]
    count, locked_until = FAILED.get(owner, (0, 0))'''),
         ('''    FAILED.pop(owner, None)
    return {"order_id": order.id, "order_number": order.number, "status": order.status,
            "total_cents": order.total_cents}''',
          '''    FAILED.pop(owner, None)
    answer = {"order_id": order.id, "order_number": order.number, "status": order.status,
              "total_cents": order.total_cents}
    PLACED[(owner, idempotency_key)] = answer
    return answer''')])], [],
     {"GC-28": "high", "GC-16": "medium"}),
    ("C5", "Update the README with the local setup steps",
     [("README.md", [("It is not meant to run.",
                      "It is not meant to run. See the parent folder for the specification.")])], [],
     {}),
    ("C6", "Use the subtotal after the coupon to decide free shipping",
     [("shop/pricing.py", [
         ('''def order_totals(cart, state, method):
    shipping = shipping_cents(method, cart.item_subtotal_cents)''',
          '''def order_totals(cart, state, method):
    shipping = shipping_cents(method, cart.item_subtotal_cents - cart.discount_cents)''')]),
      ("shop/api/checkout.py", [
          ('"price_cents": pricing.shipping_cents("standard", cart.item_subtotal_cents),',
           '"price_cents": pricing.shipping_cents("standard", cart.item_subtotal_cents - cart.discount_cents),')])],
     [],
     {"GC-21": "high", "GC-23": "medium"}),
    ("C7", "Refuse a return for an order that was not delivered",
     [("shop/api/order_returns.py", [
         ('''    order = load_order_for(user, order_id)
    days_since_delivery''',
          '''    order = load_order_for(user, order_id)
    if order.delivered_on is None:
        raise HTTPException(409, {"error": "order_not_delivered",
                                  "message": "This order has not been delivered yet."})
    days_since_delivery''')])], [],
     {"GC-10": "high", "GC-09": "medium"}),
    ("C8", "Lower the saved card limit to 3",
     [("shop/api/cards.py", [("MAX_SAVED_CARDS = 5", "MAX_SAVED_CARDS = 3")])], [],
     {"GC-30": "high"}),
    ("C9", "Add a continuous integration workflow",
     [], [(".github/workflows/ci.yml",
           "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
           "      - uses: actions/checkout@v4\n      - run: pip install pytest\n      - run: pytest\n")],
     {}),
]


def build_commits():
    """The nine commits, each with real diffs generated from the repository at HEAD."""
    head = dict(load_repo())
    commits = []
    for number, (cid, message, edits, new_files, impacted) in enumerate(_COMMITS, start=1):
        files = []
        for path, replacements in edits:
            files.append(_patch(path, head[path], _after(head[path], replacements)))
        for path, text in new_files:
            files.append(_patch(path, "", text, status="added"))
        commits.append({"id": cid, "repo": REPO_NAME, "sha": f"{number:07x}" + "0" * 33,
                        "short": f"{number:07x}", "message": message, "files": files,
                        "impacted": dict(impacted)})
    return commits


def impact_union(commits):
    """case id -> highest risk, over a set of commits."""
    rank = {"low": 1, "medium": 2, "high": 3}
    out = {}
    for commit in commits:
        for cid, risk in commit["impacted"].items():
            if cid not in out or rank[risk] > rank[out[cid]]:
                out[cid] = risk
    return out


def requirement_text():
    """The feature's text the way the app stores it: the four documents joined."""
    parts = []
    for name in docs_fixture.DOCUMENTS:
        text = (ROOT / docs_fixture.CORPUS_DIR / name).read_text(encoding="utf-8")
        parts.append(f"### Document: {name}\n{text}")
    return "\n\n".join(parts)


def fixture_hash() -> str:
    payload = {"repo": load_repo(), "cases": CASES, "key": KEY,
               "commits": [{k: v for k, v in c.items()} for c in build_commits()]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
