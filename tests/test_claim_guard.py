"""Exercise the claim guard through AgentSession with no running Meko."""
import json
import unittest

from handoff.claims import DuplicateClaimError, InvalidCorrectionError
from handoff.meko import AgentSession, MekoCallError
from handoff.schema import HandoffPacket
from test_handoff import FakeTransport, sample_packet


def session(transport, agent="agent-a", datapack="dp-1"):
    return AgentSession(agent, datapack, transport, conversation_id=f"conv-{agent}")


def packet_row(memory_id, **fields):
    return {"id": memory_id, "memory": sample_packet(**fields).to_memory_text()}


class LocalMekoResponses(FakeTransport):
    """Use wire shapes from local Meko, with separate active/promoted stores."""

    def __init__(self):
        self.active = {}
        self.promoted = {}
        super().__init__({
            "memory_search": lambda args: {"results": [
                {"id": mid, "memory": text}
                for (dp, mid), text in self.active.items() if dp == args["datapack_id"]
            ]},
            "memory_get_all": self.inventory,
            "memory_add": self.add,
            "memory_promote": self.promote,
            "conversation_add_message": {"status": "accepted", "message_id": "turn-1"},
            "artifact_put": {"artifact_id": "art-1", "content_hash": "test-hash"},
        })

    def __call__(self, name, args, client="handoff"):
        response = super().__call__(name, args, client)
        return {"jsonrpc": "2.0", "id": len(self.calls), **response}

    def inventory(self, args):
        source = self.promoted if args["promoted"] else self.active
        key = "promoted_memories" if args["promoted"] else "memories"
        rows = [{"id": mid, "data": text} for (dp, mid), text in source.items()
                if dp == args["datapack_id"]]
        return {key: rows[::-1][:20], "total": len(rows)}

    def add(self, args):
        mid = f"m{len(self.active) + len(self.promoted) + 1}"
        self.active[args["datapack_id"], mid] = args["text"]
        return {"results": [{"id": mid, "memory": args["text"], "event": "ADD"}]}

    def promote(self, args):
        for mid in args["memory_ids"]:
            key = args["datapack_id"], mid
            self.promoted[key] = self.active.pop(key)
        return {"inserted_ids": args["memory_ids"], "not_found_ids": []}


class TestClaimGuard(unittest.TestCase):
    def test_write_checks_before_artifact_packet_and_trace(self):
        transport = LocalMekoResponses()
        writer = session(transport)
        self.assertEqual(writer.write_handoff(sample_packet(), {"evidence.md": "example"}), "m1")
        self.assertEqual([name for name, _ in transport.calls], [
            "memory_search", "memory_get_all", "memory_get_all", "artifact_put", "memory_add",
            "conversation_add_message",
        ])
        for _, args in transport.calls:
            self.assertEqual(args["datapack_id"], "dp-1")
            self.assertEqual(args["agent_id"], "agent-a")
            self.assertEqual(args["conversation_id"], "conv-agent-a")

    def test_duplicate_rejected_with_audit_and_no_evidence_or_packet_write(self):
        transport = LocalMekoResponses()
        packet = sample_packet(claimed_by="agent-a")
        original = session(transport).write_handoff(packet)
        for agent in ("agent-b", "agent-a"):
            with self.subTest(agent=agent):
                transport.calls.clear()
                with self.assertRaises(DuplicateClaimError) as caught:
                    session(transport, agent).write_handoff(
                        sample_packet(claimed_by=agent), {"discard.md": "example"},
                    )
                self.assertTrue(caught.exception.audit_recorded)
                self.assertEqual([name for name, _ in transport.calls], [
                    "memory_search", "conversation_add_message",
                ])
                audit = transport.calls[-1][1]
                self.assertEqual(audit["conversation_id"], f"conv-{agent}")
                self.assertEqual(audit["metadata"], {
                    "event": "handoff.duplicate_dispatch_rejected",
                    "task_id": packet.task_id,
                    "attempted_claimed_by": agent,
                    "existing_claimed_by": "agent-a",
                    "existing_memory_id": original,
                })
        self.assertEqual(len(transport.active), 1)
        self.assertEqual(session(transport, datapack="dp-2").write_handoff(packet), "m2")

    def test_standalone_claim_is_matched_by_exact_task_id(self):
        task = sample_packet().task_id
        base = {"task_id": task, "claimed_by": "dispatcher"}
        transport = FakeTransport({"memory_search": {"results": [
            {"id": "claim-1", "memory": "CLAIM " + json.dumps(base)},
        ]}, "memory_add": {"id": "m2"}})
        with self.assertRaises(DuplicateClaimError):
            session(transport).write_handoff(sample_packet())
        self.assertEqual(session(transport).write_handoff(sample_packet(task_id=task + "-2")), "m2")
        self.assertEqual(session(transport).write_handoff(sample_packet(task_id=task.upper())), "m2")

    def test_audit_excerpts_metadata_and_other_datapacks_do_not_claim(self):
        packet = sample_packet()
        transport = FakeTransport({"memory_search": {"results": [
            {"id": "audit", "memory": "Duplicate task claim rejected\n" + packet.to_memory_text()},
            {"id": "audit-copy", "memory": "A rejected dispatch claimed no work",
             "metadata": {"task_id": packet.task_id, "claimed_by": packet.claimed_by}},
            {"id": "rejected", "memory": 'CLAIM {"task_id":"export-guard-fix",'
                                         '"claimed_by":"agent-b","event":"rejected"}'},
            {"id": "invalid", "memory": "HANDOFF task=export-guard-fix claimed_by=agent-a"},
            {"datapack_id": "dp-2", **packet_row("other-pack")},
            packet_row("prefix", task_id=packet.task_id + "-followup"),
        ]}, "memory_add": {"id": "m1"}})
        self.assertEqual(session(transport).write_handoff(packet), "m1")

    def test_audit_failure_preserves_duplicate_rejection(self):
        transport = FakeTransport({"memory_search": {"results": [packet_row("m1")]},
                                   "conversation_add_message": {"error": "audit_failed"}})
        with self.assertRaises(DuplicateClaimError) as caught:
            session(transport).write_handoff(sample_packet(), {"discard.md": "example"})
        self.assertFalse(caught.exception.audit_recorded)
        self.assertEqual(transport.calls[-1][0], "conversation_add_message")
        self.assertEqual(len(transport.calls), 2)


class TestClaimCorrections(unittest.TestCase):
    def test_cross_agent_chain_extends_promoted_legacy_packet(self):
        transport = LocalMekoResponses()
        packet = sample_packet(claimed_by="agent-a")
        transport.active["dp-1", "legacy"] = packet.to_memory_text()
        next_agent = session(transport, "agent-b")
        next_agent.request_promote("legacy", "human review required")
        self.assertIn(("dp-1", "legacy"), transport.active)
        session(transport, "human").approve_promote("legacy", "human")
        with self.assertRaises(DuplicateClaimError):
            next_agent.write_handoff(sample_packet(claimed_by="agent-b"))

        correction = sample_packet(claimed_by="agent-b")
        middle = next_agent.correct_handoff("legacy", correction, "first fix")
        newest = session(transport, "agent-c").write_handoff(sample_packet(
            claimed_by="agent-c", supersedes=middle, correction_reason="second fix",
        ))
        root = HandoffPacket.from_memory_text(transport.promoted["dp-1", "legacy"])
        updated = HandoffPacket.from_memory_text(transport.active["dp-1", middle])
        head = HandoffPacket.from_memory_text(transport.active["dp-1", newest])
        self.assertEqual(root, packet)
        self.assertEqual((updated.claimed_by, updated.supersedes), ("agent-b", "legacy"))
        self.assertEqual((head.claimed_by, head.supersedes), ("agent-c", middle))
        self.assertEqual(head.correction_reason, "second fix")
        self.assertEqual(head.decisions[0].reason, packet.decisions[0].reason)
        self.assertEqual(correction.supersedes, "legacy")
        stale = sample_packet(claimed_by="agent-b")
        with self.assertRaises(InvalidCorrectionError):
            next_agent.correct_handoff("legacy", stale, "stale target")
        self.assertIsNone(stale.supersedes)

    def test_legacy_correction_with_quoted_packet_uses_the_final_json(self):
        legacy = sample_packet(supersedes="m1", title=sample_packet().to_memory_text())
        transport = FakeTransport({"memory_search": {"results": [
            packet_row("m1"), {"id": "m2", "memory": legacy.to_memory_text()},
        ]}, "memory_add": {"id": "m3"}})
        self.assertEqual(session(transport).correct_handoff("m2", sample_packet(), "new fix"),
                         "m3")

    def test_forged_wrong_task_or_non_packet_supersedes_are_rejected(self):
        transport = FakeTransport({"memory_search": {"results": [
            packet_row("other-task", task_id="export-guard-fix-2"),
            {"id": "claim-only", "memory": 'CLAIM {"task_id":"export-guard-fix",'
                                          '"claimed_by":"dispatcher"}'},
            {"datapack_id": "dp-2", **packet_row("other-pack")},
        ]}})
        for target in ("missing", "other-task", "claim-only", "other-pack"):
            with self.subTest(target=target), self.assertRaises(InvalidCorrectionError):
                session(transport).write_handoff(
                    sample_packet(supersedes=target, correction_reason="attempt"),
                    {"discard.md": "example"},
                )
        self.assertEqual({name for name, _ in transport.calls}, {"memory_search", "memory_get_all"})

    def test_unresolvable_history_and_blank_reason_are_rejected(self):
        broken = packet_row("m2", supersedes="missing", correction_reason="old claim")
        conflict = [packet_row("m1"), packet_row("m2")]
        for rows in ([broken], conflict):
            transport = FakeTransport({"memory_search": {"results": rows}})
            with self.assertRaises(InvalidCorrectionError):
                session(transport).correct_handoff("m2", sample_packet(), "new claim")
            self.assertEqual(len(transport.calls), 3)
        transport = FakeTransport()
        with self.assertRaises(InvalidCorrectionError):
            session(transport).correct_handoff("m2", sample_packet(), "  ")
        self.assertEqual(transport.calls, [])


class TestClaimToolErrors(unittest.TestCase):
    def test_search_errors_never_start_payload_writes(self):
        failures = [
            {"jsonrpc": "2.0", "error": {"code": -32603}},
            {"result": {"isError": True, "content": [{"text": "{}"}]}},
            {"result": {"structuredContent": {"result": '{"error":"search_failed"}'}}},
            {"result": {"content": [{"text": "Error: example"}]}},
            {"result": {"content": [{"text": '{"results":"unexpected"}'}]}},
            {"jsonrpc": "2.0", "result": {"content": [{"text": "{}"}]}},
        ]
        for reply in failures:
            with self.subTest(reply=reply):
                calls = []

                def transport(name, args, client="handoff"):
                    calls.append(name)
                    return reply

                with self.assertRaises(MekoCallError):
                    session(transport).write_handoff(sample_packet(), {"discard.md": "example"})
                self.assertEqual(calls, ["memory_search"])

    def test_promoted_lookup_errors_and_missing_write_id_stop_the_write_flow(self):
        transport = LocalMekoResponses()
        transport.results["memory_get_all"] = {"error": "list_failed"}
        with self.assertRaises(MekoCallError):
            session(transport).write_handoff(sample_packet(), {"discard.md": "example"})
        self.assertEqual([name for name, _ in transport.calls], ["memory_search", "memory_get_all"])

        transport = LocalMekoResponses()
        transport.results["memory_add"] = {"results": []}
        with self.assertRaisesRegex(MekoCallError, "missing handoff memory ID"):
            session(transport).write_handoff(sample_packet())
        self.assertEqual([name for name, _ in transport.calls], [
            "memory_search", "memory_get_all", "memory_get_all", "memory_add",
        ])
