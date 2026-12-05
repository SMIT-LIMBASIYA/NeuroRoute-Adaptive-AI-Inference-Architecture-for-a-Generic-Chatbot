"""Evaluation (docs/DESIGN.md section 8): metrics, golden set, an offline run, and saved reports."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from neuroroute.eval import EvalRunner, build_eval_setup, list_reports, load_dataset, load_report, save_report
from neuroroute.eval.dataset import KB_TYPES, USERS
from neuroroute.eval.metrics import (answer_relevance, context_relevance, doc_id, groundedness, is_hedge,
                                     keyword_correctness, mean, percentile, retrieval_metrics)


class MetricTests(unittest.TestCase):
    def test_retrieval_metrics(self):
        ids = ["a#0", "b#1", "a#2", "c#0", "d#0"]
        m = retrieval_metrics(ids, {"a", "c"}, 5)
        self.assertEqual(m["recall@5"], 1.0)
        self.assertEqual(m["precision@5"], 0.6)  # three of five chunks come from a relevant document
        self.assertEqual(m["mrr"], 1.0)
        self.assertEqual(m["hit@5"], 1.0)
        miss = retrieval_metrics(["x#0", "y#0"], {"a"}, 5)
        self.assertEqual((miss["recall@5"], miss["mrr"], miss["hit@5"]), (0.0, 0.0, 0.0))
        self.assertEqual(retrieval_metrics(["b#1", "a#0"], {"a"}, 5)["mrr"], 0.5)
        self.assertEqual(retrieval_metrics(ids, set(), 5), {})
        self.assertEqual(doc_id("events-summit#2"), "events-summit")

    def test_keyword_correctness(self):
        answer = "Workshops cost **15 dollars** for non-members."
        self.assertEqual(keyword_correctness(answer, ["15 dollars", "free"], []), 0.5)
        self.assertEqual(keyword_correctness(answer, ["fifteen|15 dollars"], []), 1.0)
        self.assertEqual(keyword_correctness(answer, ["15 dollars"], ["non-members"]), 0.0)
        self.assertEqual(keyword_correctness(answer, [], []), 1.0)

    def test_rag_triad_heuristics(self):
        q = "When is the Annual Summit?"
        ctx = "The Annual Summit is held on 14 March in the main hall."
        self.assertGreater(context_relevance(q, [ctx]), context_relevance(q, ["Refunds take fourteen days."]))
        self.assertGreater(groundedness("The Annual Summit is on 14 March.", ctx), groundedness("Dragons fly.", ctx))
        self.assertEqual(groundedness("anything", ""), 0.0)
        self.assertEqual(answer_relevance(q, "I don't have that information."), 0.0)
        self.assertTrue(is_hedge("I don't have that information."))

    def test_aggregates(self):
        self.assertEqual(percentile([], 0.95), 0.0)
        self.assertEqual(percentile([1, 2, 3, 4, 100], 0.5), 3)
        self.assertEqual(percentile([1, 2, 3, 4, 100], 0.95), 100)
        self.assertEqual(mean([1.0, None, 3.0]), 2.0)
        self.assertIsNone(mean([None]))


class GoldenSetTests(unittest.TestCase):
    def test_dataset_is_well_formed(self):
        name, items = load_dataset()
        self.assertEqual(name, "golden_set")
        self.assertGreaterEqual(len(items), 30)
        self.assertEqual(len({i.id for i in items}), len(items))
        types = {i.type for i in items}
        for t in ("public", "multi_part", "risky", "followup", "personal", "unknown", "blocked"):
            self.assertIn(t, types)
        for item in items:
            self.assertTrue(item.expected_routes, item.id)
            self.assertIn(item.user, USERS, item.id)
            if item.type in KB_TYPES and item.type != "mixed":
                self.assertTrue(item.relevant_docs, item.id)
            if item.type == "followup":
                self.assertTrue(item.history, item.id)


class OfflineRunTests(unittest.TestCase):
    """A small offline run: mock models, no network, a temporary results folder."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.env = mock.patch.dict(os.environ, {"NEUROROUTE_EVAL_DIR": cls.tmp.name})
        cls.env.start()
        name, items = load_dataset()
        wanted = ("public", "followup", "personal", "unknown", "blocked")
        cls.items = [next(i for i in items if i.type == t) for t in wanted]
        setup = build_eval_setup(llm="mock", kb="sample")
        cls.report = EvalRunner(setup).run(cls.items, name)
        setup.pipeline.close()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def test_report_has_every_metric(self):
        r = self.report
        self.assertEqual(r["items_count"], len(self.items))
        nr = r["summary"]["neuroroute"]
        for key in ("correctness", "pass_rate", "latency", "cost", "retrieval", "rag_triad", "route_accuracy"):
            self.assertIn(key, nr)
        self.assertIn("p95_ms", nr["latency"])
        self.assertIn("per_1k_usd", nr["cost"])
        self.assertIn("reranked", nr["retrieval"])
        self.assertEqual(nr["rag_triad"]["source"], "heuristic")  # no judge in mock mode
        self.assertEqual(len(r["summary"]["baselines"]), 2)  # simple system on M1 and on M3

    def test_items_carry_trace_and_checks(self):
        for item in self.report["items"]:
            self.assertIn("trace", item)
            self.assertIn("route", item)
        blocked = next(i for i in self.report["items"] if i["type"] == "blocked")
        self.assertEqual(blocked["correctness"], 1.0)

    def test_save_list_and_load(self):
        path = save_report(self.report)
        self.assertTrue(path.exists())
        self.assertTrue(str(path).startswith(self.tmp.name))
        listed = list_reports()
        self.assertEqual(listed[0]["run_id"], self.report["run_id"])
        self.assertEqual(load_report(self.report["run_id"])["run_id"], self.report["run_id"])

    def test_load_refuses_path_like_ids(self):
        for bad in ("../secrets", "a/b", "..\\x", ""):
            self.assertIsNone(load_report(bad))


if __name__ == "__main__":
    unittest.main()
