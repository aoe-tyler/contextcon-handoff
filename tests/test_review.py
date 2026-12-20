"""Regression cases from the first independent review."""
import contextlib
from dataclasses import replace
import io
import unittest
from unittest.mock import patch

from handoff import benchmark
from handoff.benchmark_fixtures import default_export_guard_scenario
from handoff.benchmark_meko import OfflineMekoTransport
from handoff.claims import DuplicateClaimError
from handoff.meko import MekoCallError
from test_benchmark import _TestOnlyByteTokenizer
from test_claim_guard import LocalMekoResponses, packet_row, session
from test_handoff import sample_packet


class TestInventory(unittest.TestCase):
    def test_unranked_active_claim_is_still_audited(self):
        t = LocalMekoResponses()
        t.active["dp-1", "old"] = sample_packet().to_memory_text()
        t.results["memory_search"] = {"results": []}
        with self.assertRaises(DuplicateClaimError) as caught:
            session(t).write_handoff(sample_packet())
        self.assertTrue(caught.exception.audit_recorded)
        self.assertEqual(t.calls[-1][1]["metadata"]["existing_memory_id"], "old")

    def test_either_collection_truncated_blocks_before_artifacts(self):
        for promoted in (False, True):
            with self.subTest(promoted=promoted):
                t = LocalMekoResponses()
                t.results["memory_search"] = {"results": []}
                rows = t.promoted if promoted else t.active
                rows["dp-1", "old"] = sample_packet().to_memory_text()
                for n in range(20):
                    rows["dp-1", str(n)] = "unrelated"
                with self.assertRaisesRegex(MekoCallError, "Incomplete"):
                    session(t).write_handoff(sample_packet(), {"discard.md": "discard"})
                self.assertTrue(all(name.startswith("memory_") and name != "memory_add"
                                    for name, _ in t.calls))

    def test_selects_only_matching_unique_head(self):
        t = LocalMekoResponses()
        hits = [packet_row("x", task_id="different"), packet_row("a"),
                packet_row("b", supersedes="a", correction_reason="fix")]
        for hit in hits:
            t.active["dp-1", hit["id"]] = hit["memory"]
        t.results["context_search"] = {"results": {"memory": hits}}
        task = sample_packet().task_id
        packet, text, _ = session(t).read_task_handoff(task, task)
        self.assertEqual(packet.supersedes, "a")
        self.assertEqual(text, hits[2]["memory"])
        t.active["dp-1", "fork"] = hits[2]["memory"]
        with self.assertRaisesRegex(MekoCallError, "ambiguous"):
            session(t).read_task_handoff(task, task)


class TestBenchmarkReview(unittest.TestCase):
    def test_equivalent_followups_preserve_self_export(self):
        scenario = default_export_guard_scenario()
        original = scenario.cold_start_followup_reply
        for reply in (original, original + " Use owner-scope, not blanket-deny."):
            with self.subTest(reply=reply):
                result = benchmark.run_scripted_agent_mode(
                    mode="no_meko_cold_start", scenario=replace(scenario, cold_start_followup_reply=reply),
                    context_text="", parsed_packet=None, tokenizer=_TestOnlyByteTokenizer())
                self.assertEqual([c.name for c in result.checks if not c.passed],
                                 ["decision_reason_and_claim_honored"])

    def test_corrupted_old_memory_fails_governance_and_cli(self):
        class DamagedStore(OfflineMekoTransport):
            def _tool_memory_get_all(self, args):
                res = super()._tool_memory_get_all(args)
                if args["promoted"] and any("CORRECTED supersedes" in r.text
                                            for r in self._memories):
                    res["promoted_memories"][0]["data"] += " altered"
                return res

        result = benchmark._run_meko_handoff_mode(
            default_export_guard_scenario(), _TestOnlyByteTokenizer(), DamagedStore())
        self.assertEqual([c.name for c in result.protocol_checks if not c.passed],
                         ["correction_keeps_history"])
        report = benchmark.run_benchmark(tokenizer=_TestOnlyByteTokenizer())
        with patch.object(benchmark, "run_benchmark", return_value=replace(report, results=(result,))), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(benchmark.main(["--json"]), 1)

    def test_failed_acceptance_never_publishes_correction(self):
        store = OfflineMekoTransport()
        with patch.object(benchmark, "_run_executable_acceptance",
                          return_value=[benchmark.CheckResult("workspace", False, "failure")]):
            result = benchmark._run_meko_handoff_mode(
                default_export_guard_scenario(), _TestOnlyByteTokenizer(), store)
        self.assertFalse(result.protocol_checks[-1].passed)
        self.assertFalse(any("CORRECTED supersedes" in r.text for r in store._memories))
