"""Matching generated cases against the criteria written in Jira tickets.

Embedding similarity is stood in for by a bag-of-words vector, so a text is close to
another exactly when they share most of their words and the tests stay deterministic."""
import hashlib
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../app")))

from testgen import tickets  # noqa: E402
from testgen.service import EXACT_STEP, stale_for_tickets  # noqa: E402
from tests.test_rag_evidence_sufficiency import ScenarioLLM, ScenarioStore, _run  # noqa: E402

_FILLER = {"a", "an", "the", "of", "to", "and", "is", "are", "in", "on", "at", "for", "with", "that"}


class WordEmbedder:
    def embed(self, text, task="document"):
        vector = [0.0] * 256
        for word in re.findall(r"[a-z0-9]+", str(text).lower()):
            if word not in _FILLER:
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 256] += 1.0
        return vector


def steps_of(case):
    return [{"action": s.get("content", ""), "expected": s.get("expectedResult", "")}
            for s in case.get("steps") or []]


TICKETS = """\
### Jira: SH-1 (Epic) — Shopping cart
Status: To Do  Priority: Medium
Description:
## Background
Shoppers lose their basket when the session ends and this epic fixes that.
## Scope
- Persistent cart stored on the server for guests and signed-in users.
## Business rules
- A cart holds at most 20 distinct lines and 10 units per line.
## Acceptance criteria
- Refreshing the confirmation page does not create a second order.
## Out of scope
- Wishlists and saved payment methods are planned for later.
## Risks and open questions
- Do we reserve stock while the customer is in checkout?
### Jira: SH-2 (Story) — Confirmation
Status: To Do  Priority: Medium
Description:
As a customer I get a confirmation once.
### Acceptance criteria
- The confirmation email arrives within 2 minutes of the order.
Linked: relates to SH-9 — Refunds
Comments:
- Asha: remember to ask finance about the cap
"""


class ReadingCriteria(unittest.TestCase):
    def test_takes_scope_rules_and_acceptance_criteria_and_nothing_else(self):
        found = {c["id"]: c["text"] for c in tickets.criteria(TICKETS)}
        self.assertEqual(
            {"SH-1#1": "Persistent cart stored on the server for guests and signed-in users.",
             "SH-1#2": "A cart holds at most 20 distinct lines and 10 units per line.",
             "SH-1#3": "Refreshing the confirmation page does not create a second order.",
             "SH-2#1": "The confirmation email arrives within 2 minutes of the order."}, found)

    def test_background_out_of_scope_questions_links_and_comments_are_skipped(self):
        text = " ".join(c["text"] for c in tickets.criteria(TICKETS))
        for left_out in ("lose their basket", "Wishlists", "reserve stock", "finance", "Refunds"):
            self.assertNotIn(left_out, text)

    def test_a_ticket_without_criteria_uses_its_description_list_then_its_sentences(self):
        listed = tickets.criteria("### Jira: A-1 (Task) — T\nDescription:\n- Users can reset a password by email.\n")
        prose = tickets.criteria("### Jira: A-2 (Task) — T\nDescription:\nUsers can reset a password by email. Links expire after one hour.\n")
        self.assertEqual(["Users can reset a password by email."], [c["text"] for c in listed])
        self.assertEqual(2, len(prose))

    def test_text_that_is_not_a_ticket_gives_nothing(self):
        self.assertEqual([], tickets.criteria("Just a pasted requirement document."))

    def test_the_acceptance_criteria_custom_field_is_read(self):
        text = "### Jira: A-3 (Story) — T\nDescription:\nAs a user I log in.\nAcceptance criteria:\nLogin fails after five wrong passwords.\n"
        self.assertEqual(["Login fails after five wrong passwords."], [c["text"] for c in tickets.criteria(text)])


def _case(title, intent="", *steps):
    return {"title": title, "intent": intent,
            "steps": [{"content": c, "expectedResult": e} for c, e in steps] or
                     [{"content": intent or title, "expectedResult": f"{title} holds as the ticket says"}]}


FILLER_STEP = ("Add lines", "The described observable outcome occurs.")
UNITS = [{"id": "SH-1#2", "key": "SH-1", "text": "A cart holds at most 20 distinct lines and 10 units per line."},
         {"id": "SH-2#1", "key": "SH-2", "text": "The confirmation email arrives within 2 minutes of the order."}]
FREE = {"id": "SH-3#1", "key": "SH-3",
        "text": 'Given an items subtotal of £50.00, then Standard delivery shows "Free" and costs £0.00.'}
CHARGED = {"id": "SH-3#2", "key": "SH-3",
           "text": "Given an items subtotal of £49.99, then Standard delivery is charged at £4.99."}


class RepeatsAndRelevance(unittest.TestCase):
    def tidy(self, suites, carried=(), units=UNITS):
        return tickets.tidy(suites, units, list(carried), WordEmbedder().embed, steps_of)

    def test_the_same_rule_written_twice_keeps_the_one_with_more_to_check(self):
        weak = _case("Cart holds at most 20 distinct lines", "", ("Add lines", "Lines are added"))
        strong = _case("A cart holds at most 20 distinct lines", "",
                       ("Add a 21st line", "The line is refused"), ("Check the cart", "It still has 20 lines"))
        kept, rejected, *_ = self.tidy({"e2e_tests": [weak], "business_tests": [strong]})
        self.assertEqual([strong], kept["business_tests"])
        self.assertEqual([(weak, tickets.REASON_REPEAT)], rejected)

    def test_a_case_that_repeats_one_the_version_already_holds_is_dropped(self):
        held = {"title": "A cart holds at most 20 distinct lines", "metadata": {"intent": ""}, "steps": []}
        kept, rejected, *_ = self.tidy({"business_tests": [_case("A cart holds at most 20 distinct lines")]}, [held])
        self.assertEqual([], kept["business_tests"])
        self.assertEqual(tickets.REASON_REPEAT, rejected[0][1])

    def test_two_different_rules_are_both_kept_and_labelled_with_their_ticket(self):
        a = _case("A cart holds at most 20 distinct lines", "at most 20 distinct lines per cart")
        b = _case("Confirmation email arrives within 2 minutes", "email arrives within 2 minutes of the order")
        kept, rejected, *_ = self.tidy({"business_tests": [a, b]})
        self.assertEqual([], rejected)
        self.assertEqual(["SH-1", "SH-2"], [c["ticket"] for c in kept["business_tests"]])
        self.assertTrue(all(c["criterion"] and c["trace_score"] >= tickets.COVERED for c in kept["business_tests"]))

    def test_a_case_about_something_no_ticket_says_is_dropped(self):
        stray = _case("Concurrent websocket reconnect storms", "handles reconnect storms")
        kept, rejected, *_ = self.tidy({"edge_cases": [stray]})
        self.assertEqual([], kept["edge_cases"])
        self.assertEqual(tickets.REASON_NOT_IN_TICKETS, rejected[0][1])

    def test_a_case_whose_last_step_expects_nothing_in_particular_is_dropped(self):
        journey = _case("Confirmation email arrives within 2 minutes", "email within 2 minutes",
                        ("Place an order", "An order number is shown"), ("Wait", "The described observable outcome occurs."))
        kept, rejected, *_ = self.tidy({"e2e_tests": [journey]})
        self.assertEqual([], kept["e2e_tests"])
        self.assertEqual(tickets.REASON_NO_RESULTS, rejected[0][1])

    def test_a_step_written_twice_is_kept_once(self):
        case = _case("A cart holds at most 20 distinct lines", "",
                     ("Add a line", "It is added"), ("Add a line", "It is added"), ("Add a 21st line", "It is refused"))
        kept, *_ = self.tidy({"business_tests": [case]})
        self.assertEqual(["Add a line", "Add a 21st line"], [s["content"] for s in kept["business_tests"][0]["steps"]])

    def test_two_cases_with_the_same_steps_are_the_same_test_whatever_their_titles(self):
        steps = (("Attempt a payment with a declined card", "Payment is declined"),)
        decline = {"id": "S#3", "key": "S", "text": "A declined payment shows the shopper the decline message."}
        first = _case("A declined payment shows the shopper the decline message", "", *steps)
        second = _case("Declined payment shows the shopper a decline message", "", *steps)
        kept, rejected, *_ = self.tidy({"business_tests": [first, second]}, units=[decline])
        self.assertEqual(1, len(kept["business_tests"]))
        self.assertEqual(tickets.REASON_REPEAT, rejected[0][1])

    def test_a_boundary_case_is_not_a_repeat_of_a_near_identical_case_with_other_numbers(self):
        rule = {"id": "S#4", "key": "S", "text": "Standard delivery is free when the subtotal is 50 pounds or more."}
        over = _case("Standard delivery is free when the subtotal is more than 50 pounds", "",
                     ("Check out with a subtotal of 60 pounds", "Standard delivery shows Free"))
        boundary = _case("Standard delivery is free when the subtotal is 50 pounds or more", "",
                         ("Check out with a subtotal of exactly 50 pounds", "Standard delivery shows Free at exactly 50 pounds"))
        kept, *_ = self.tidy({"business_tests": [over, boundary]}, units=[rule])
        self.assertEqual(2, len(kept["business_tests"]))

    def test_a_validation_case_filed_as_edge_is_the_same_test_when_it_names_the_same_criterion(self):
        functional = _case("Phone number must have 7 to 15 digits", "A phone number has 7 to 15 digits")
        edge = _case("Invalid phone number format", "A phone number outside 7 to 15 digits is rejected")
        phone = {"id": "S#1", "key": "S", "text": "A phone number, when entered, has 7 to 15 digits."}
        kept, rejected, *_ = self.tidy({"business_tests": [functional], "edge_cases": [edge]}, units=[phone])
        self.assertEqual([edge], [c for c, _ in rejected])

    def test_a_boundary_case_is_filed_under_the_sentence_whose_numbers_it_states(self):
        at_limit = _case("Standard delivery is free at exactly £50.00", "At £50.00 delivery shows Free and costs £0.00",
                         ("Set subtotal to £50.00", 'Delivery shows "Free"'))
        kept, *_ = self.tidy({"business_tests": [at_limit]}, units=[CHARGED, FREE])
        self.assertEqual(FREE["text"], kept["business_tests"][0]["criterion"])


class GapsInCoverage(unittest.TestCase):
    def setUp(self):
        self.embed = WordEmbedder().embed
        self.vectors = [self.embed(u["text"]) for u in UNITS]

    def held(self, *cases, carried=()):
        return tickets.held_cases({"business_tests": list(cases)}, list(carried), self.embed, steps_of)

    def test_only_criteria_without_a_close_case_are_open(self):
        held = self.held(_case("A cart holds at most 20 distinct lines", "at most 20 distinct lines and 10 units per line"))
        self.assertEqual(["SH-2#1"], [g["id"] for g in tickets.open_criteria(UNITS, self.vectors, held)])

    def test_a_sentence_an_epic_and_its_story_both_state_is_asked_for_once(self):
        twin = {"id": "SH-3#1", "key": "SH-3", "text": UNITS[1]["text"]}
        units = [*UNITS, twin]
        vectors = [self.embed(u["text"]) for u in units]
        self.assertEqual(["SH-1#2", "SH-2#1"], [g["id"] for g in tickets.open_criteria(units, vectors, [])])

    def test_two_sentences_that_differ_only_in_a_number_are_asked_for_separately(self):
        vectors = [self.embed(u["text"]) for u in (FREE, CHARGED)]
        self.assertEqual(["SH-3#1", "SH-3#2"], [g["id"] for g in tickets.open_criteria([FREE, CHARGED], vectors, [])])

    def test_a_case_about_49_99_does_not_cover_the_sentence_about_50_00(self):
        case = _case("Standard delivery is charged at £4.99 below £50.00", "Subtotal of £49.99 is charged £4.99 delivery",
                     ("Set subtotal to £49.99", "Delivery is charged at £4.99"))
        vectors = [self.embed(u["text"]) for u in (FREE, CHARGED)]
        open_ids = [g["id"] for g in tickets.open_criteria([FREE, CHARGED], vectors, self.held(case))]
        self.assertEqual(["SH-3#1"], open_ids)

    def test_a_quoted_message_must_appear_for_a_case_to_cover_it(self):
        message = {"id": "S#1", "key": "S", "text": 'Given a declined card, then the shopper sees "Your payment was declined".'}
        vector = [self.embed(message["text"])]
        title = "Given a declined card then the shopper sees your payment error"
        wrong = _case(title, "", ("Pay with a declined card", "A generic error is shown"))
        right = _case(title, "", ("Pay with a declined card", "The shopper sees: Your payment was declined"))
        self.assertEqual(["S#1"], [g["id"] for g in tickets.open_criteria([message], vector, self.held(wrong))])
        self.assertEqual([], tickets.open_criteria([message], vector, self.held(right)))

    def test_a_number_only_in_the_intent_does_not_cover_a_sentence_if_the_steps_never_state_it(self):
        sentence = {"id": "S#2", "key": "S", "text": "A cart holds at most 20 distinct lines."}
        vector = [self.embed(sentence["text"])]
        only_in_intent = _case("A cart holds at most 20 distinct lines", "at most 20 distinct lines per cart",
                               ("Add many lines", "The cart refuses more lines"))
        in_steps = _case("A cart holds at most 20 distinct lines", "at most 20 distinct lines per cart",
                         ("Add a 21st line to a cart of 20 lines", "The cart refuses the 21st line"))
        self.assertEqual(["S#2"], [g["id"] for g in tickets.open_criteria([sentence], vector, self.held(only_in_intent))])
        self.assertEqual([], tickets.open_criteria([sentence], vector, self.held(in_steps)))

    def test_a_close_case_that_never_mentions_the_sentence_does_not_cover_it(self):
        """No numbers to check, so only the wording tells "exactly one order" from "no second order on refresh"."""
        sentence = {"id": "S#6", "key": "S",
                    "text": "Given I refresh the confirmation page or press the browser Back button, then no second order is created."}
        vector = [self.embed(sentence["text"])]
        near = _case("Each payment creates exactly one order", "",
                     ("Pay with a valid card", "Exactly one order is created and the confirmation page is shown"))
        real = _case("Refresh the confirmation page or press the browser Back button, then no second order is created", "",
                     ("Refresh the confirmation page", "No second order is created"),
                     ("Press the browser Back button", "No second order is created"))
        self.assertEqual(["S#6"], [g["id"] for g in tickets.open_criteria([sentence], vector, self.held(near))])
        self.assertEqual([], tickets.open_criteria([sentence], vector, self.held(real)))

    def test_a_carried_case_with_no_real_steps_does_not_count_as_coverage(self):
        def carried(last):
            return {"title": "Confirmation email arrives within 2 minutes", "metadata": {"intent": "within 2 minutes of the order"},
                    "steps": [{"action": "Place an order", "expected": "An order number is shown"},
                              {"action": "Wait", "expected": last}]}
        for last, open_ids in (("The described observable outcome occurs.", ["SH-2#1"]), ("An email arrives within 2 minutes", [])):
            held = self.held(carried=[carried(last)])
            self.assertEqual(open_ids, [g["id"] for g in tickets.open_criteria([UNITS[1]], [self.vectors[1]], held)])

    def test_a_gap_case_may_probe_a_limit_in_a_step_but_not_assert_a_new_number(self):
        limit = {"id": "S#9", "key": "S", "text": "Full name is at most 80 characters."}
        probe = {**_case("Full name is at most 80 characters", "",
                         ("Enter a full name of 81 characters and continue", "The name is rejected: a full name is at most 80 characters")),
                 "unit": "S#9"}
        asserts = {**_case("Full name is at most 80 characters", "",
                           ("Enter a long full name and continue", "A name of 81 characters is rejected: a full name is at most 80 characters")),
                   "unit": "S#9"}
        accepted, _, _ = tickets.accept_gap_cases([probe], [limit], [], self.embed, steps_of)
        self.assertEqual(1, len(accepted))
        accepted, _, refused = tickets.accept_gap_cases([asserts], [limit], [], self.embed, steps_of)
        self.assertEqual(([], "asserts a number the sentence lacks"), (accepted, refused[0][1]))

    def test_a_gap_case_with_a_vague_title_is_judged_by_its_steps(self):
        sentence = {"id": "S#8", "key": "S", "text": "Standard delivery is £4.99 and is selected by default."}
        case = {**_case("Default delivery", "", ("Open checkout", "Standard delivery is £4.99 and is selected by default")),
                "unit": "S#8"}
        accepted, left, _ = tickets.accept_gap_cases([case], [sentence], [], self.embed, steps_of)
        self.assertEqual(([], 1), ([], len(accepted)))

    def test_a_case_written_for_a_gap_is_kept_only_when_it_stays_on_the_criterion(self):
        good = {**_case("Confirmation email arrives within 2 minutes", "the email arrives within 2 minutes of the order"),
                "unit": "SH-2#1"}
        invented = {**_case("Email within 5 minutes", "the confirmation email arrives within 5 minutes of the order"),
                    "unit": "SH-2#1"}
        off_topic = {**_case("Warehouse pallet labelling", "labels are printed"), "unit": "SH-2#1"}
        wrong_id = {**good, "unit": "SH-9#9"}
        no_results = {**_case("Confirmation email arrives within 2 minutes", "the email arrives within 2 minutes of the order",
                              ("Place an order", "The described observable outcome occurs.")), "unit": "SH-2#1"}
        drops_the_number = {**_case("Confirmation email arrives promptly", "the confirmation email arrives promptly after the order of the"),
                            "unit": "SH-2#1"}
        gaps = [UNITS[1]]

        for bad in (invented, off_topic, wrong_id, no_results, drops_the_number):
            accepted, left, refused = tickets.accept_gap_cases([bad], gaps, [], self.embed, steps_of)
            self.assertEqual(([], ["SH-2#1"]), (accepted, [g["id"] for g in left]), bad["title"])
            self.assertEqual(1, len(refused))
        accepted, left, refused = tickets.accept_gap_cases([good], gaps, [], self.embed, steps_of)
        self.assertEqual(("SH-2", [], []), (accepted[0]["ticket"], left, refused))


class OlderCases(unittest.TestCase):
    """A case written before these checks is carried into a ticket-only version only if it passes them."""

    def test_steps_that_never_say_what_to_expect_keep_a_case_out(self):
        case = {"type": "e2e", "steps": ["Proceed to checkout -> The described observable outcome occurs."]}
        self.assertEqual("its steps never say what to expect", stale_for_tickets(case))

    def test_a_repeated_step_keeps_a_case_out(self):
        case = {"type": "functional", "steps": ["Pay -> Paid", "Pay -> Paid"]}
        self.assertEqual("it repeats a step", stale_for_tickets(case))

    def test_a_case_with_real_steps_is_carried(self):
        self.assertIsNone(stale_for_tickets({"type": "functional", "steps": ["Pay -> An order is created"]}))
        self.assertIsNone(stale_for_tickets({"type": "functional", "steps": []}))


# ------------------------------------------------------------------ the whole pipeline
CHUNKS = [("business", "A cart holds at most 20 distinct lines and 10 units per line."),
          ("e2e", "Refreshing the confirmation page does not create a second order.")]


class TicketLLM(ScenarioLLM):
    def __init__(self, gap_cases, retry_cases=None, **kw):
        super().__init__(**kw)
        self.gap_cases = gap_cases
        self.retry_cases = retry_cases
        self.gap_prompts = []

    def chat_json(self, system, user, **kwargs):
        if "Generate one test case for each uncovered Jira criterion" in user:
            self.gap_prompts.append(user)
            if len(self.gap_prompts) > 1 and self.retry_cases is not None:
                return {"business_tests": self.retry_cases}
            return {"business_tests": self.gap_cases}
        return super().chat_json(system, user, **kwargs)


def _store():
    store = ScenarioStore(
        name="Shopping cart", summary="Cart", text=TICKETS, chunks=CHUNKS,
        business_context={"prd": {"requirements": [c["text"] for c in tickets.criteria(TICKETS)]}})
    for index, row in enumerate(store.fchunks.rows):
        row["source"] = f"jira:SH-{index + 1}"
    return store


PAYLOAD = {
    "e2e_tests": [],
    "edge_cases": [],
    "business_tests": [
        _case("A cart holds at most 20 distinct lines", "A cart holds at most 20 distinct lines and 10 units per line",
              ("Add a 21st line", "A cart holds at most 20 distinct lines, so the line is refused"),
              ("Add more units to one line", "A line holds at most 10 units, so extra units are refused")),
        _case("Cart holds at most 20 distinct lines", "A cart holds at most 20 distinct lines and 10 units per line",
              ("Add lines", "The described observable outcome occurs.")),
        _case("Refreshing the confirmation page does not create a second order", "",
              ("Refresh the page", "Only one order exists")),
        _case("Refreshing the confirmation page does not create a second order", "",
              ("Press refresh", "Still one order")),
        _case("Persistent cart stored on the server for guests and signed-in users", "",
              ("Close the browser and return", "The same cart is shown")),
    ],
}
GAP_CASE = {"unit": "SH-2#1", "title": "Confirmation email arrives within 2 minutes",
            "intent": "The confirmation email arrives within 2 minutes of the order.", "priority": "High",
            "steps": [{"content": "Place an order", "expectedResult": "An email arrives within 2 minutes"}]}


class WholeRun(unittest.TestCase):
    def run_it(self, gap_cases, retry_cases=None):
        store = _store()
        llm = TicketLLM(gap_cases, retry_cases, e2e_payload=PAYLOAD)
        return store, llm, _run(store, llm, WordEmbedder())

    def test_bad_cases_are_dropped_and_the_untested_criterion_gets_its_test(self):
        store, llm, result = self.run_it([GAP_CASE])
        titles = sorted(case["title"] for case in store.created)
        self.assertEqual(
            ["A cart holds at most 20 distinct lines",
             "Confirmation email arrives within 2 minutes",
             "Persistent cart stored on the server for guests and signed-in users",
             "Refreshing the confirmation page does not create a second order"], titles)
        self.assertEqual(1, result["tickets"]["repeats_dropped"])
        self.assertEqual(1, result["tickets"]["no_expected_results"])
        self.assertEqual(1, result["tickets"]["tests_added"])
        self.assertEqual([], result["tickets"]["criteria_without_test"])

    def test_the_gap_prompt_is_given_only_the_open_criteria_verbatim(self):
        _, llm, _ = self.run_it([GAP_CASE])
        (prompt,) = llm.calls_matching("Generate one test case for each uncovered Jira criterion")
        self.assertIn("SH-2#1: The confirmation email arrives within 2 minutes of the order.", prompt)
        self.assertNotIn("SH-1#3", prompt)

    def test_every_saved_case_names_the_ticket_line_it_tests(self):
        store, *_ = self.run_it([GAP_CASE])
        for case in store.created:
            meta = case.get("metadata") or case
            self.assertTrue(meta.get("ticket") and meta.get("criterion"), case["title"])

    def test_a_gap_case_that_invents_a_number_is_refused_and_reported(self):
        invented = {**GAP_CASE, "title": "Email within 5 minutes",
                    "intent": "The confirmation email arrives within 5 minutes of the order."}
        store, _, result = self.run_it([invented])
        self.assertNotIn("Email within 5 minutes", {c["title"] for c in store.created})
        self.assertEqual(["SH-2#1"], result["tickets"]["criteria_without_test"])
        self.assertTrue(any("tickets:" in w for w in result["warnings"]))

    def test_the_report_counts_lines_per_ticket_and_quotes_the_open_ones(self):
        """The New feature page draws its coverage bars and its list of untested lines from these."""
        invented = {**GAP_CASE, "title": "Email within 5 minutes",
                    "intent": "The confirmation email arrives within 5 minutes of the order."}
        _, _, result = self.run_it([invented])
        report = result["tickets"]
        rows = {row["key"]: row for row in report["by_ticket"]}
        self.assertEqual(["SH-1", "SH-2"], [row["key"] for row in report["by_ticket"]])
        self.assertEqual(report["criteria"], sum(row["lines"] for row in rows.values()))
        self.assertEqual(rows["SH-1"]["lines"], rows["SH-1"]["with_test"])
        self.assertEqual(rows["SH-2"]["lines"] - 1, rows["SH-2"]["with_test"])
        self.assertEqual([{"id": "SH-2#1",
                           "text": "The confirmation email arrives within 2 minutes of the order."}],
                         report["open_lines"])

    def test_a_refused_gap_case_is_asked_for_once_more_with_the_reason(self):
        invented = {**GAP_CASE, "title": "Email within 5 minutes",
                    "intent": "The confirmation email arrives within 5 minutes of the order."}
        store, llm, result = self.run_it([invented], retry_cases=[GAP_CASE])
        self.assertEqual(2, len(llm.gap_prompts))
        self.assertIn("your last test for this line was refused: asserts a number the sentence lacks",
                      llm.gap_prompts[1])
        self.assertNotIn("was refused", llm.gap_prompts[0])
        self.assertIn("Confirmation email arrives within 2 minutes", {c["title"] for c in store.created})
        self.assertEqual([], result["tickets"]["criteria_without_test"])

    def test_steps_are_reused_only_when_they_are_word_for_word_the_same(self):
        """"City is required" must not stand in for "Country is required": tickets state exact values."""
        seen = []

        def record(store):
            original = store.get_or_create_step

            def wrapper(action, expected, embedding, auto_reuse):
                seen.append(auto_reuse)
                return original(action, expected, embedding, auto_reuse)
            store.get_or_create_step = wrapper

        store = _store()
        record(store)
        _run(store, TicketLLM([GAP_CASE], e2e_payload=PAYLOAD), WordEmbedder())
        self.assertTrue(seen and set(seen) == {EXACT_STEP})
        seen.clear()
        documents = _store()
        documents.fchunks.rows[0]["source"] = "prd.md"
        record(documents)
        _run(documents, TicketLLM([GAP_CASE], e2e_payload=PAYLOAD), WordEmbedder())
        self.assertTrue(seen and EXACT_STEP not in seen)

    def test_documents_alongside_tickets_do_not_use_this_path(self):
        store = _store()
        store.fchunks.rows[0]["source"] = "prd.md"
        result = _run(store, TicketLLM([GAP_CASE], e2e_payload=PAYLOAD), WordEmbedder())
        self.assertNotIn("tickets", result)


if __name__ == "__main__":
    unittest.main()
