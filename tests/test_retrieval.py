"""Step 4c: Qdrant-style retrieval, the reranker and KnowledgeSearch (retrieve 20 -> rerank -> top 5)."""

from __future__ import annotations

import unittest
from unittest import mock

from neuroroute import Settings, User, build_offline
from neuroroute.core.schemas import Chunk
from neuroroute.factory import make_reranker
from neuroroute.steps.step4_context import KnowledgeSearch
from neuroroute.steps.step4_context.reranker import HybridLexicalReranker, NoReranker, build_reranker

from tests.helpers import VISITOR

STAFF = User("staff1", "staff", authenticated=True)


def chunks() -> list[Chunk]:
    # The vector order puts the right answer last; the words say otherwise.
    return [
        Chunk("policy-leave#0", "Members can pause their membership for up to six months.", 0.62),
        Chunk("events-summit#0", "The Annual Summit is held every March in the main hall.", 0.58),
        Chunk("events-workshops#0", "Workshops cost 15 dollars for non-members and are free for members.", 0.41),
    ]


class RerankerTests(unittest.TestCase):
    def test_lexical_reranker_promotes_the_matching_chunk(self):
        ranked = HybridLexicalReranker().rerank("How much do workshops cost for non-members?", chunks(), 2)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0].id, "events-workshops#0")
        self.assertGreaterEqual(ranked[0].rerank_score, ranked[1].rerank_score)
        self.assertAlmostEqual(ranked[0].score, 0.41)  # the vector score is kept for the UI and metrics

    def test_rerank_scores_are_between_0_and_1(self):
        for c in HybridLexicalReranker().rerank("summit march", chunks(), 3):
            self.assertGreaterEqual(c.rerank_score, 0.0)
            self.assertLessEqual(c.rerank_score, 1.0)

    def test_empty_and_none(self):
        self.assertEqual(HybridLexicalReranker().rerank("anything", [], 5), [])
        self.assertEqual([c.id for c in NoReranker().rerank("q", chunks(), 2)], ["policy-leave#0", "events-summit#0"])
        self.assertEqual(build_reranker("none").name, "none")
        self.assertEqual(build_reranker("lexical").name, "lexical")

    def test_cross_encoder_falls_back_to_lexical_without_sentence_transformers(self):
        settings = Settings()
        settings.reranker = "cross-encoder"
        with mock.patch("neuroroute.factory.build_reranker", side_effect=ImportError("no sentence-transformers")):
            self.assertEqual(make_reranker(settings).name, "lexical")


class KnowledgeSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nr = build_offline(Settings())

    @classmethod
    def tearDownClass(cls):
        cls.nr.close()

    def test_fetches_candidates_then_keeps_top_k(self):
        search: KnowledgeSearch = self.nr.search
        candidates = search.candidates_for("How much do workshops cost?", VISITOR, None)
        self.assertGreater(len(candidates), search.top_k)
        self.assertLessEqual(len(candidates), search.candidates)
        ranked = search.rerank("How much do workshops cost?", candidates)
        self.assertEqual(len(ranked), search.top_k)
        self.assertTrue(ranked[0].id.startswith("events-workshops"))

    def test_wrong_category_guess_falls_back_to_the_whole_kb(self):
        ranked = self.nr.search.search("How much do workshops cost?", VISITOR, "billing")
        self.assertTrue(any(c.id.startswith("events-workshops") for c in ranked))

    def test_visibility_filter_applies_before_reranking(self):
        q = "escalate unresolved complaints operations manager"
        public = self.nr.search.search(q, VISITOR, None)
        self.assertTrue(all(c.visibility == "public" for c in public))
        staff = self.nr.search.search(q, STAFF, None)
        self.assertTrue(any(c.visibility == "staff" for c in staff))

    def test_trace_records_retrieval_and_rerank(self):
        from neuroroute.core.trace import Tracer

        tracer = Tracer()
        self.nr.search.search("When is the Annual Summit?", VISITOR, "events", tracer=tracer)
        steps = {s["step"]: s for s in tracer.as_list()}
        self.assertIn("retrieval", steps)
        self.assertIn("rerank", steps)
        detail = steps["rerank"]["detail"]
        self.assertEqual(detail["kept"], min(self.nr.search.top_k, detail["of"]))
        self.assertEqual(steps["retrieval"]["detail"]["candidates"], detail["of"])


if __name__ == "__main__":
    unittest.main()
