"""Step 3 (JEV routing) and step 5a (tier selection, escalation, budget ceiling)."""

from __future__ import annotations

import unittest

from neuroroute import Route, Settings
from neuroroute.core.schemas import Decision
from neuroroute.ops.sample_data import create_demo_database
from neuroroute.steps.step3_routing.jev import JEVDecisionEngine
from neuroroute.steps.step4_context.sql_tool import SQLTool
from neuroroute.steps.step5_inference.tiers import TierSelector


def decision(complexity: float, risky: bool = False, category: str = "general") -> Decision:
    return Decision(Route.RAG, False, complexity, risky, category)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.jev = JEVDecisionEngine(Settings(), SQLTool(create_demo_database()))

    def test_personal_public_mixed(self):
        self.assertEqual(self.jev.decide("Which events am I registered for?").route, Route.SQL)
        self.assertEqual(self.jev.decide("When is the Annual Summit?").route, Route.RAG)
        self.assertEqual(self.jev.decide("My registration: what is the refund policy?").route, Route.AGENTIC)
        self.assertEqual(self.jev.decide("What is the status of my support tickets?").route, Route.SQL)

    def test_profile_questions_read_the_users_record(self):
        # "what is my X" used to score one personal signal against one knowledge signal and go to the KB.
        for q in ("What is my name?", "what's my name", "Who am I?", "tell me my name", "What is my email?",
                  "what is my email address?", "What is my membership plan?", "what is my name and email?"):
            d = self.jev.decide(q)
            self.assertEqual(d.route, Route.SQL, q)
            self.assertTrue(d.is_personal, q)

    def test_how_to_questions_about_my_record_also_need_the_kb(self):
        for q in ("How do I change my email?", "I want to update my name", "How can I change my name?"):
            self.assertEqual(self.jev.decide(q).route, Route.AGENTIC, q)

    def test_mentioning_my_name_is_not_a_name_lookup(self):
        self.assertEqual(self.jev.decide("My name is Smit, when is the Annual Summit?").route, Route.RAG)
        self.assertFalse(SQLTool(create_demo_database()).has_intent("who am i supposed to contact about refunds"))

    def test_risk_and_complexity(self):
        d = self.jev.decide("Explain how I can appeal a disciplinary decision and compare the options")
        self.assertTrue(d.risky)
        self.assertGreater(d.complexity, 0.35)


class TierSelectionTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.sel = TierSelector(self.settings)

    def test_tier_selection(self):
        self.assertEqual(self.sel.select(decision(0.1)), "M1")
        self.assertEqual(self.sel.select(decision(0.1, risky=True)), "M2")  # risky floor
        self.assertEqual(self.sel.select(decision(0.9)), "M3")
        self.assertEqual(self.sel.escalate(["M1"]), "M2")
        self.assertIsNone(self.sel.escalate(["M3"]))
        self.settings.load_shedding = True
        self.assertEqual(self.sel.select(decision(0.5)), "M1")

    def test_budget_ceiling_caps_the_start_tier(self):
        self.assertEqual(self.sel.select(decision(0.9), ceiling="M2"), "M2")
        self.assertEqual(self.sel.select(decision(0.9), ceiling="M1"), "M1")
        self.assertEqual(self.sel.select(decision(0.1), ceiling="M2"), "M1")  # a ceiling never raises

    def test_risky_questions_keep_m2_under_a_hard_budget(self):
        self.assertEqual(self.sel.select(decision(0.9, risky=True), ceiling="M1"), "M2")
        self.assertEqual(TierSelector.effective_ceiling(decision(0.1, risky=True), "M1"), "M2")
        self.assertIsNone(TierSelector.effective_ceiling(decision(0.1, risky=True), None))

    def test_escalation_stops_at_the_ceiling(self):
        self.assertEqual(self.sel.escalate(["M1"], ceiling="M2"), "M2")
        self.assertIsNone(self.sel.escalate(["M2"], ceiling="M2"))
        self.assertIsNone(self.sel.escalate(["M1"], ceiling="M1"))


if __name__ == "__main__":
    unittest.main()
