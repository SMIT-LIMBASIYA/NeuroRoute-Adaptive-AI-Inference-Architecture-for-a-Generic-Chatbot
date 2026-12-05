"""Step 6: confidence score, verifier, and the per-step tracer."""

from __future__ import annotations

import unittest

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

    def test_report_serialises_for_the_ui(self):
        d = ConfidenceScorer().score("When is the summit?", "The Annual Summit is on 14 March.", CONTEXT, []).as_dict()
        for key in ("score", "retrieval", "groundedness", "coverage", "verifier", "hedged"):
            self.assertIn(key, d)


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
