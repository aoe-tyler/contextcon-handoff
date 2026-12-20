"""Behavior tests for the Handoff protocol layer.

The only mock is the network boundary (MCP transport); schema, session
injection, pending-review queue and supersedes logic run for real.
"""
import json
import unittest

from handoff.schema import HandoffPacket, Decision, ValidationError
from handoff.meko import AgentSession


def sample_packet(**kw):
    base = dict(
        task_id="export-guard-fix",
        title="Fix missing owner check on export endpoint",
        claimed_by="claude_code:agent-a",
        done=["Confirmed export endpoint lacks owner check"],
        blocked=[],
        next_steps=["Add owner-scope check", "Cross-user regression test"],
        forbidden=["Do not blanket-deny self-export", "Do not re-dispatch: already claimed"],
        evidence=["artifact:export-guard-evidence.md"],
        decisions=[Decision(decision="owner-scope, not blanket deny",
                            reason="Subscribers can already export own data via UI")],
    )
    base.update(kw)
    return HandoffPacket(**base)


class TestSchema(unittest.TestCase):
    def test_packet_round_trips_through_memory_text(self):
        p = sample_packet()
        q = HandoffPacket.from_memory_text(p.to_memory_text())
        self.assertEqual(q.task_id, p.task_id)
        self.assertEqual(q.next_steps, p.next_steps)
        self.assertEqual(q.forbidden, p.forbidden)
        self.assertEqual(q.decisions[0].reason, p.decisions[0].reason)

    def test_decision_reason_is_required_because_reasoning_does_not_cross_agents(self):
        with self.assertRaises(ValidationError):
            sample_packet(decisions=[Decision(decision="x", reason="")]).validate()

    def test_next_steps_required_so_receiver_can_continue(self):
        with self.assertRaises(ValidationError):
            sample_packet(next_steps=[]).validate()

    def test_memory_text_is_human_readable_for_semantic_search(self):
        text = sample_packet().to_memory_text()
        for marker in ("HANDOFF", "DONE", "NEXT", "FORBIDDEN", "WHY"):
            self.assertIn(marker, text)


class FakeTransport:
    """Records MCP tool calls; returns canned results per tool name."""

    def __init__(self, results=None):
        self.calls = []
        self.results = results or {}

    def __call__(self, name, args, client="handoff"):
        self.calls.append((name, dict(args)))
        defaults = {"memory_search": {"results": []},
                    "memory_get_all": {"promoted_memories" if args.get("promoted") else "memories": [],
                                       "total": 0}}
        payload = self.results.get(name, defaults.get(name, {}))
        if callable(payload):
            payload = payload(args)
        return {"result": {"content": [{"type": "text",
                                         "text": json.dumps(payload)}]}}


def make_session(transport, agent="claude_code:agent-a"):
    return AgentSession(agent_id=agent, datapack_id="dp-1",
                        transport=transport,
                        conversation_id="conv-own")


class TestSessionInjection(unittest.TestCase):
    def test_every_call_carries_own_conversation_id_and_agent_id(self):
        t = FakeTransport({"memory_add": {"memory_id": "m1"}})
        s = make_session(t)
        s.write_handoff(sample_packet())
        for name, args in t.calls:
            self.assertEqual(args.get("conversation_id"), "conv-own", name)
            self.assertEqual(args.get("agent_id"), "claude_code:agent-a", name)

    def test_write_handoff_stores_packet_and_decision_trace(self):
        t = FakeTransport({"memory_add": {"memory_id": "m1"}})
        s = make_session(t)
        mid = s.write_handoff(sample_packet())
        self.assertEqual(mid, "m1")
        names = [n for n, _ in t.calls]
        self.assertIn("memory_add", names)
        self.assertIn("conversation_add_message", names)
        msg = dict(t.calls[names.index("conversation_add_message")][1])
        self.assertIn("owner-scope", msg["reasoning"])


class TestPromoteApprovalQueue(unittest.TestCase):
    def test_request_promote_does_not_promote_until_human_approves(self):
        t = FakeTransport({"memory_add": {"memory_id": "pending-1"}})
        s = make_session(t)
        s.request_promote("m1", reason="team should know this")
        names = [n for n, _ in t.calls]
        self.assertNotIn("memory_promote", names)
        pending_text = t.calls[0][1]["text"]
        self.assertIn("PROMOTE-PENDING", pending_text)
        self.assertIn("m1", pending_text)

    def test_approve_promote_calls_memory_promote_and_marks_approved(self):
        t = FakeTransport({"memory_add": {"memory_id": "ok-1"},
                           "memory_promote": {"promoted": ["m1"]}})
        s = make_session(t)
        s.approve_promote("m1", approver="human:tyler")
        names = [n for n, _ in t.calls]
        self.assertIn("memory_promote", names)
        promote_args = t.calls[names.index("memory_promote")][1]
        self.assertEqual(promote_args["memory_ids"], ["m1"])
        self.assertTrue(any("PROMOTE-APPROVED" in a.get("text", "")
                            for n, a in t.calls if n == "memory_add"))


class TestCorrectionSupersedes(unittest.TestCase):
    def test_correction_writes_new_packet_linked_to_old_and_keeps_history(self):
        t = FakeTransport({"memory_add": {"memory_id": "m2"},
                           "memory_search": {"results": [
                               {"id": "m1", "memory": sample_packet().to_memory_text()}
                           ]}})
        s = make_session(t)
        fixed = sample_packet(done=["Corrected: guard exists, scope is wrong"])
        new_id = s.correct_handoff("m1", fixed, reason="first read missed wrapper")
        self.assertEqual(new_id, "m2")
        texts = [a["text"] for n, a in t.calls if n == "memory_add"]
        self.assertTrue(any("supersedes" in x and "m1" in x for x in texts))
        # history is kept: we never delete or update the old memory
        names = [n for n, _ in t.calls]
        self.assertNotIn("memory_delete_by_id", names)
        self.assertNotIn("memory_update", names)


class TestReadHandoffRealShape(unittest.TestCase):
    def test_parses_meko_context_search_shape(self):
        # Shape captured from local Meko 1.20261215.0 on 2026-12-20:
        # {"results": {"memory": [{"memory": "<text>", "score": ...}],
        #              "conversation": {"hits": [{"content": ...}]}}}
        packet = sample_packet()
        t = FakeTransport({"context_search": {"results": {
            "knowledge_base": [],
            "memory": [{"id": "m1", "memory": packet.to_memory_text(),
                        "score": 0.58}],
            "conversation": {"hits": [{"content": "unrelated"}]}}}})
        s = make_session(t, agent="codex:agent-b")
        got, _ = s.read_handoff("export guard handoff")
        self.assertIsNotNone(got)
        self.assertEqual(got.task_id, "export-guard-fix")
        self.assertEqual(got.decisions[0].decision,
                         "owner-scope, not blanket deny")


if __name__ == "__main__":
    unittest.main()