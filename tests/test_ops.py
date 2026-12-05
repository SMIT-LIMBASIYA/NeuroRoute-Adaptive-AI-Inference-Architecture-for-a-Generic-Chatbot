"""Running it: daily budget cap and adaptive tuning."""

from __future__ import annotations

import unittest

from neuroroute import Settings, build_offline
from neuroroute.ops.budget import BudgetGuard
from neuroroute.ops.tuning import AdaptiveTuner

from tests.helpers import ASHA, ask

DAY = 86_400.0
NOON = 20_000 * DAY + 12 * 3600  # a fixed UTC noon
RISKY = ("Explain how the conduct complaint process works and how I can appeal a decision, "
         "and what happens if I miss the deadline?")
MULTI_PART = "When are workshops, what do they cost for non-members, and how many seats?"


class BudgetGuardTests(unittest.TestCase):
    def test_no_limit_means_off(self):
        guard = BudgetGuard(0)
        guard.add(100)
        self.assertEqual((guard.level(), guard.ceiling()), ("off", None))

    def test_levels_and_ceilings(self):
        now = [NOON]
        guard = BudgetGuard(10.0, soft_ratio=0.8, clock=lambda: now[0])
        self.assertEqual((guard.level(), guard.ceiling()), ("normal", None))
        guard.add(8.0)
        self.assertEqual((guard.level(), guard.ceiling()), ("soft", "M2"))
        guard.add(2.0)
        self.assertEqual((guard.level(), guard.ceiling()), ("hard", "M1"))
        status = guard.status()
        self.assertEqual(status["spent_usd"], 10.0)
        self.assertEqual(status["used_ratio"], 1.0)

    def test_new_utc_day_resets_the_spend(self):
        now = [NOON]
        guard = BudgetGuard(10.0, clock=lambda: now[0])
        guard.add(12.0)
        self.assertEqual(guard.level(), "hard")
        now[0] += DAY
        self.assertEqual(guard.level(), "normal")

    def test_restart_reloads_the_day_from_request_logs(self):
        seen = []

        def spent_since(ts):
            seen.append(ts)
            return 9.0

        guard = BudgetGuard(10.0, spent_since=spent_since, clock=lambda: NOON)
        self.assertEqual(guard.level(), "soft")
        self.assertEqual(seen, [NOON - 12 * 3600])  # from midnight UTC


class PipelineBudgetTests(unittest.TestCase):
    def setUp(self):
        self.nr = build_offline(Settings())

    def tearDown(self):
        self.nr.close()

    def exhaust(self):
        self.nr.budget = BudgetGuard(0.01)
        self.nr.budget.add(1.0)

    def test_spend_is_counted(self):
        self.nr.budget = BudgetGuard(1000.0)
        r = ask(self.nr, "When do orientation sessions run for new members?")
        self.assertAlmostEqual(self.nr.budget.spent_today(), r.cost_usd, places=9)
        self.assertEqual(r.budget_level, "normal")

    def test_hard_budget_keeps_public_questions_on_m1(self):
        self.exhaust()
        r = ask(self.nr, MULTI_PART)
        self.assertEqual(r.budget_level, "hard")
        self.assertEqual(r.tier_path, ["M1"])  # no escalation past the ceiling
        self.assertEqual(r.validation["budget"]["tier_ceiling"], "M1")

    def test_hard_budget_still_gives_risky_questions_m2(self):
        self.exhaust()
        r = ask(self.nr, RISKY, ASHA)
        self.assertEqual(r.tier_path[0], "M2")
        self.assertNotIn("M3", r.tier_path)


class TuningTests(unittest.TestCase):
    def test_tuner_moves_failing_category_to_m2(self):
        nr = build_offline(Settings())
        tuner = AdaptiveTuner(nr.settings, nr.log_store, min_samples=3)
        for _ in range(3):
            r = ask(nr, "Is there free parking at the venue for the Summit?")
            self.assertEqual(r.tier_path[0], "M1")
        changes = tuner.run()
        self.assertTrue(any(c.kind == "category_tier" and c.new == "M2" for c in changes))
        r = ask(nr, "Is there free parking at the venue for the Summit?")
        self.assertEqual(r.tier_path[0], "M2")
        nr.close()


if __name__ == "__main__":
    unittest.main()
