"""docs/DESIGN.md section 6: the cost formulas reproduce the published figures."""

from __future__ import annotations

import unittest

from neuroroute.core.config import MODEL_CATALOG
from neuroroute.ops.cost import call_cost, planned_monthly_cost, planned_request_cost, planned_simple_system_cost


class CostTests(unittest.TestCase):
    def test_per_request_costs_match_readme(self):
        self.assertAlmostEqual(planned_request_cost(MODEL_CATALOG["haiku-5.5"]), 0.00017, places=5)
        self.assertAlmostEqual(planned_request_cost(MODEL_CATALOG["grok-4.3"]), 0.00145, places=5)
        self.assertAlmostEqual(planned_request_cost(MODEL_CATALOG["grok-4.7"]), 0.00289, places=5)

    def test_monthly_costs_match_readme(self):
        self.assertAlmostEqual(planned_monthly_cost("case1")["total"], 2680, delta=10)
        self.assertAlmostEqual(planned_monthly_cost("case2")["total"], 3710, delta=10)
        self.assertAlmostEqual(planned_simple_system_cost("grok-4.7"), 8524, delta=5)
        self.assertAlmostEqual(planned_simple_system_cost("haiku-5.5"), 511, delta=5)

    def test_call_cost_bills_reasoning_as_output(self):
        spec = MODEL_CATALOG["grok-4.3"]
        self.assertAlmostEqual(call_cost(spec, 0, 0, 0, 0, 500) * 1_000_000, 500 * 2.50)


if __name__ == "__main__":
    unittest.main()
