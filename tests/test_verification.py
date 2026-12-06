"""Step 6: confidence score, verifier, and the per-step tracer."""

from __future__ import annotations

import unittest

from neuroroute.core.text import content_words
from neuroroute.core.trace import Tracer
from neuroroute.steps.step6_verification.confidence import ConfidenceScorer

CONTEXT = "The Annual Summit is on 14 March. Doors open at 8:30."


class ConfidenceTests(unittest.TestCase):
    def test_hedged_answer_scores_low(self):
        report = ConfidenceScorer().score("When is the summit?", "I don't have that information.",
                                          "The summit is on 14 March.", [])
        self.assertTrue(report.hedged)
        self.assertLessEqual(report.score, 0.2)

    def test_grounded_answer_scores_higher_than_ungrounded(self):
        s = ConfidenceScorer()
        good = s.score("When is the summit?", "The Annual Summit is on 14 March.", CONTEXT, [])
        bad = s.score("When is the summit?", "Dragons guard the treasury vault.", CONTEXT, [])
        self.assertGreater(good.score, bad.score)
        self.assertGreater(good.groundedness, bad.groundedness)

    def test_answer_that_gives_the_value_is_not_penalised(self):
        # A correct answer names the company; it does not repeat the word "name".
        context = "[company-profile] Organization Name: NeuroRoute Collective (operating as NeuroRoute)."
        s = ConfidenceScorer()
        for q, a in (("What is company name?", "The company is NeuroRoute Collective [company-profile]."),
                     ("What is the name of the organization?", "It is NeuroRoute Collective, operating as NeuroRoute.")):
            report = s.score(q, a, context, [])
            self.assertEqual(report.coverage, 1.0, q)
            self.assertGreaterEqual(report.score, 0.7, q)

    def test_counts_and_times_answer_how_many_and_opening_hours(self):
        s = ConfidenceScorer()
        seats = "Seats are limited to forty people per workshop."
        self.assertGreaterEqual(s.score("How many seats are available per workshop?", seats, seats, []).coverage, 0.75)
        hours = "The support team answers questions Monday to Friday from 9:00 to 17:00."
        self.assertEqual(s.score("What are the support team's opening hours?", hours, hours, []).coverage, 1.0)

    def test_a_price_does_not_answer_how_many_seats(self):
        # The number must sit in a sentence about that part of the question.
        answer = "Workshops are free for members and cost 15 dollars for non-members."
        report = ConfidenceScorer().score("When are workshops, what do they cost for non-members, and how many seats?",
                                          answer, answer, [])
        self.assertLess(report.coverage, 0.7)

    def test_a_number_about_something_else_does_not_answer_how_much(self):
        # "three months" is how long a pause lasts, not how much notice is needed.
        context = ("[policy-leave] Members can pause their membership for up to three months per year. "
                   "A pause request must be submitted at least seven days before the pause starts.")
        wrong = ConfidenceScorer().score("How much notice is needed for a membership pause request?",
                                         "Members can pause their membership for up to three months per year.",
                                         context, [])
        self.assertLess(wrong.coverage, 0.5)
        self.assertLess(wrong.score, 0.7)

    def test_off_topic_answer_still_scores_low(self):
        context = ("[company-profile] Organization Name: NeuroRoute Collective. "
                   "[events-workshops] Workshops run on the first Saturday of each month from 10:00 to 13:00.")
        s = ConfidenceScorer()
        wrong = s.score("What is the company name?", "Workshops run on the first Saturday of each month.", context, [])
        self.assertEqual(wrong.coverage, 0.0)
        self.assertLess(wrong.score, 0.7)
        # A citation id is not an answer: "[policy-refund]" must not cover "refund policy".
        cited = s.score("What is the refund policy?", "Doors open at 8:30 [policy-refund].",
                        "[policy-refund] Doors open at 8:30.", [])
        self.assertEqual(cited.coverage, 0.0)

    def test_report_serialises_for_the_ui(self):
        d = ConfidenceScorer().score("When is the summit?", "The Annual Summit is on 14 March.", CONTEXT, []).as_dict()
        for key in ("score", "retrieval", "groundedness", "coverage", "verifier", "hedged"):
            self.assertIn(key, d)


class ContentWordTests(unittest.TestCase):
    def test_contractions_and_possessives_keep_the_base_word(self):
        self.assertEqual(content_words("What are the support team's opening hours?"), {"support", "team", "open", "hour"})
        self.assertEqual(content_words("what's my name"), {"name"})
        self.assertEqual(content_words("I'm new and don't know"), {"new"})

    def test_plurals_ending_in_ies_match_the_singular(self):
        self.assertEqual(content_words("policies"), content_words("policy"))
        self.assertEqual(content_words("summaries categories"), content_words("summary category"))

    def test_instruction_verbs_are_not_topic_words(self):
        self.assertEqual(content_words("explain the top 5 policies"), {"top", "policy"})
        self.assertEqual(content_words("Describe and summarize the refund policy in detail"), {"refund", "policy"})


class TracerTests(unittest.TestCase):
    def test_steps_are_timed_and_ordered(self):
        t = Tracer()
        with t.step("a", "Step A") as s:
            s.detail["x"] = 1
        t.add("b", "Step B", status="skip")
        steps = t.as_list()
        self.assertEqual([s["step"] for s in steps], ["a", "b"])
        self.assertEqual(steps[0]["detail"], {"x": 1})
        self.assertEqual(steps[1]["status"], "skip")
        self.assertLessEqual(steps[0]["start_ms"], steps[1]["start_ms"])

    def test_errors_mark_the_step_failed(self):
        t = Tracer()
        with self.assertRaises(ValueError):
            with t.step("boom", "Boom"):
                raise ValueError("bad")
        step = t.as_list()[0]
        self.assertEqual(step["status"], "fail")
        self.assertIn("ValueError", step["detail"]["error"])

    def test_listener_gets_start_and_end_events(self):
        events = []
        t = Tracer(events.append)
        with t.step("a", "Step A") as s:
            s.detail["x"] = 1
        t.add("b", "Step B", status="skip")
        self.assertEqual([(e["type"], e["step"]) for e in events],
                         [("step_start", "a"), ("step_end", "a"), ("step_end", "b")])
        self.assertIsNone(events[0]["ms"])  # still running
        self.assertGreaterEqual(events[1]["ms"], 0)
        self.assertEqual(events[1]["detail"], {"x": 1})
        self.assertEqual(events[0]["start_ms"], events[1]["start_ms"])  # the UI pairs start and end by this

    def test_broken_listener_never_fails_the_request(self):
        def broken(_event):
            raise RuntimeError("listener bug")

        t = Tracer(broken)
        with t.step("a", "Step A"):
            pass
        self.assertEqual(t.as_list()[0]["status"], "ok")

    def test_parallel_declaration_tags_steps_once(self):
        t = Tracer()
        t.parallel(["routing"], ["embed", "cache"])
        for name in ("routing", "embed", "cache", "retrieval", "routing"):
            t.add(name, name)
        tags = [(s.step, s.group, s.lane) for s in t.steps]
        self.assertEqual(tags, [("routing", "p1", 0), ("embed", "p1", 1), ("cache", "p1", 1),
                                ("retrieval", None, None), ("routing", None, None)])
        t.parallel(["x"], ["y"])
        t.add("x", "x")
        self.assertEqual(t.steps[-1].group, "p2")


if __name__ == "__main__":
    unittest.main()
