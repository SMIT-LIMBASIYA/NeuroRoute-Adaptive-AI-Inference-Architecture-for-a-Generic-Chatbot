"""Step 2: conversation memory and follow-up rewriting."""

from __future__ import annotations

import unittest

from neuroroute import Route, Settings, build_offline
from neuroroute.core.config import MODEL_CATALOG
from neuroroute.steps.step2_memory import FollowUpResolver, InMemoryConversationMemory, Turn, session_key
from neuroroute.steps.step2_memory.followup import history_for_prompt
from neuroroute.steps.step5_inference.llm import MockLLM

from tests.helpers import ASHA, BEN, VISITOR, ask

WORKSHOP_PRICE = "How much do workshops cost for non-members?"


def turn(standalone: str, answer: str = "An answer.") -> Turn:
    return Turn(standalone, standalone, answer, "rag", "events")


class MemoryStoreTests(unittest.TestCase):
    def test_keeps_only_the_last_turns(self):
        mem = InMemoryConversationMemory(max_turns=3)
        for i in range(5):
            mem.append("u1:s1", turn(f"question {i}"))
        self.assertEqual([t.question for t in mem.history("u1:s1")], ["question 2", "question 3", "question 4"])

    def test_idle_sessions_expire(self):
        now = [1000.0]
        mem = InMemoryConversationMemory(ttl_seconds=60, clock=lambda: now[0])
        mem.append("u1:s1", turn("q"))
        now[0] += 30
        self.assertEqual(len(mem.history("u1:s1")), 1)
        now[0] += 61
        self.assertEqual(mem.history("u1:s1"), [])

    def test_least_recently_used_session_is_dropped(self):
        mem = InMemoryConversationMemory(max_sessions=2)
        for key in ("a", "b", "c"):
            mem.append(key, turn("q"))
        self.assertEqual(mem.history("a"), [])
        self.assertEqual(len(mem.history("c")), 1)

    def test_session_key_is_per_user(self):
        self.assertIsNone(session_key("u1", None))
        self.assertNotEqual(session_key("u1", "s"), session_key("u2", "s"))
        self.assertEqual(session_key(None, "s"), "anonymous:s")


class FollowUpResolverTests(unittest.TestCase):
    def setUp(self):
        self.resolver = FollowUpResolver()
        self.history = [turn(WORKSHOP_PRICE)]

    def test_detects_follow_ups(self):
        for q in ("and for members?", "what about refunds?", "how long does it take?", "price?"):
            self.assertTrue(self.resolver.is_followup(q, self.history), q)

    def test_full_questions_are_not_follow_ups(self):
        self.assertFalse(self.resolver.is_followup("When is the Annual Summit?", self.history))
        self.assertFalse(self.resolver.is_followup("and for members?", []))  # nothing to follow

    def test_rules_add_the_previous_topic(self):
        r = self.resolver.resolve("and for members?", self.history)
        self.assertTrue(r.is_followup)
        self.assertEqual(r.method, "rules")
        self.assertIn("workshops", r.standalone)
        self.assertFalse(r.standalone.startswith("and"))

    def test_rewriter_model_is_used_when_configured(self):
        llm = MockLLM(MODEL_CATALOG["haiku-5.5"], responder=lambda s, u: "How much do workshops cost for members?")
        r = FollowUpResolver(llm).resolve("and for members?", self.history)
        self.assertEqual((r.method, r.standalone), ("llm", "How much do workshops cost for members?"))
        self.assertGreater(r.cost_usd, 0)

    def test_rewriter_failure_falls_back_to_rules(self):
        def broken(system, message):
            raise RuntimeError("provider down")

        r = FollowUpResolver(MockLLM(MODEL_CATALOG["haiku-5.5"], responder=broken)).resolve(
            "and for members?", self.history)
        self.assertEqual(r.method, "rules")

    def test_history_for_prompt_truncates_long_answers(self):
        text = history_for_prompt([turn("q1", "x" * 1000)], max_chars=50)
        self.assertIn("User: q1", text)
        self.assertIn("x" * 50 + "...", text)
        self.assertNotIn("x" * 51, text)
        self.assertIsNone(history_for_prompt([]))


class PipelineMemoryTests(unittest.TestCase):
    def setUp(self):
        self.nr = build_offline(Settings())

    def tearDown(self):
        self.nr.close()

    def test_follow_up_in_the_same_session_is_rewritten(self):
        first = ask(self.nr, WORKSHOP_PRICE, session_id="s1")
        self.assertFalse(first.is_followup)
        follow = ask(self.nr, "and for members?", session_id="s1")
        self.assertTrue(follow.is_followup)
        self.assertIn("workshops", follow.standalone_query)
        self.assertEqual(follow.route, Route.RAG)
        self.assertIn("free for members", follow.answer)
        self.assertEqual(len(self.nr.memory.history(session_key(None, "s1"))), 2)

    def test_no_session_means_no_memory(self):
        ask(self.nr, WORKSHOP_PRICE)
        r = ask(self.nr, "and for members?")
        self.assertFalse(r.is_followup)

    def test_sessions_are_not_shared_between_users(self):
        ask(self.nr, WORKSHOP_PRICE, ASHA, session_id="shared")
        r = ask(self.nr, "and for members?", BEN, session_id="shared")
        self.assertFalse(r.is_followup)
        self.assertEqual(self.nr.memory.history(session_key(BEN.id, "shared"))[0].question, "and for members?")

    def test_follow_up_of_a_personal_conversation_is_not_cached(self):
        ask(self.nr, "Which events am I registered for?", ASHA, session_id="p1")
        r = ask(self.nr, "and when does it start?", ASHA, session_id="p1")
        self.assertTrue(r.is_followup)
        self.assertFalse(r.validation["cache_write"]["written"])
        self.assertIn("follow-up of a personal conversation", r.validation["cache_write"]["skipped"])
        self.assertEqual(len(self.nr.cache), 0)

    def test_clear_session(self):
        ask(self.nr, WORKSHOP_PRICE, VISITOR, session_id="s2")
        self.nr.clear_session(None, "s2")
        self.assertEqual(self.nr.memory.history(session_key(None, "s2")), [])
        self.assertFalse(ask(self.nr, "and for members?", session_id="s2").is_followup)


if __name__ == "__main__":
    unittest.main()
