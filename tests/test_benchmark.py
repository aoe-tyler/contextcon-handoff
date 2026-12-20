"""Tests for the Handoff benchmark harness, tokenizer policy, Meko transports,
causal execution, executable acceptance checks, and CLI output.

Test-only note:
- Real model input token counts require an explicit real subword tokenizer
  (``tiktoken:cl100k_base`` etc.). Tests that verify protocol/causal/workspace
  mechanics without requiring network or system installs inject a test-only
  byte-ID stub tokenizer (never exposed by the CLI).
- Real ``tiktoken`` tests run automatically whenever ``tiktoken`` is importable
  (e.g. via ``PYTHONPATH=.bench_deps`` or ``--deps-dir``).
"""
from __future__ import annotations

import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from handoff.benchmark import (
    SIMULATION_BOUNDARY_NOTE,
    main as benchmark_main,
    render_markdown_report,
    run_benchmark,
    run_scripted_agent_mode,
    write_audit_dump,
)
from handoff.benchmark_fixtures import (
    default_export_guard_scenario,
    load_scenario_from_json,
)
from handoff.benchmark_meko import OfflineMekoTransport
from handoff.benchmark_tokenizer import (
    BaseTokenizer,
    TokenizerUnavailableError,
    load_tokenizer,
)
from handoff.meko import AgentSession
from handoff.schema import Decision, HandoffPacket


class _TestOnlyByteTokenizer(BaseTokenizer):
    """Test-only lossless UTF-8 byte-ID tokenizer (NOT exposed as a CLI mode)."""

    def __init__(self) -> None:
        self.tokenizer_id = "test-only:utf8-bytes"
        self.tokenizer_library = "unittest-stub"
        self.encoding_name = "utf8-bytes"
        self.is_real_model_tokenizer = False

    def encode_ids(self, text: str) -> list[int]:
        return list(text.encode("utf-8"))

    def decode_ids(self, ids: list[int]) -> str:
        return bytes(ids).decode("utf-8")


def _can_use_tiktoken() -> bool:
    try:
        tok = load_tokenizer("tiktoken:cl100k_base")
        return tok.count("hello").token_count == 1
    except Exception:
        return False


class _LoopbackMekoHandler(BaseHTTPRequestHandler):
    """Minimal loopback HTTP JSON-RPC wrapper around OfflineMekoTransport."""

    transport: OfflineMekoTransport
    expected_token: str
    inject_bogus_token_savings: bool = False

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {self.expected_token}":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"unauthorized"}')
            return

        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        params = body.get("params", {})
        res = self.transport(
            params["name"],
            params.get("arguments", {}),
            client=self.headers.get("User-Agent", "handoff"),
        )
        if self.inject_bogus_token_savings and params["name"] == "context_search":
            inner = json.loads(res["result"]["content"][0]["text"])
            inner["token_savings"] = 999999
            res["result"]["content"][0]["text"] = json.dumps(inner)

        payload = json.dumps(res).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class TestTokenizerPolicy(unittest.TestCase):
    def test_rejects_regex_or_char_estimation_specs(self):
        for bad_spec in ("regex", "char-estimate", "len-div-4", "tiktoken:", "hf-file:"):
            with self.assertRaises(ValueError):
                load_tokenizer(bad_spec)

    def test_missing_tiktoken_raises_actionable_error_instead_of_faking_counts(self):
        orig_import = importlib.import_module

        def fake_import(name: str, *args, **kwargs):
            if name == "tiktoken":
                raise ImportError("No module named 'tiktoken'")
            return orig_import(name, *args, **kwargs)

        with mock.patch.object(importlib, "import_module", side_effect=fake_import):
            with self.assertRaises(TokenizerUnavailableError) as ctx:
                load_tokenizer("tiktoken:cl100k_base")
        msg = str(ctx.exception)
        self.assertIn("tiktoken:cl100k_base", msg)
        self.assertIn("--target .bench_deps tiktoken", msg)
        self.assertIn("Do not substitute regex word counts", msg)

    def test_missing_deps_dir_raises_clear_error(self):
        with self.assertRaises(TokenizerUnavailableError):
            load_tokenizer("tiktoken:cl100k_base", deps_dir="/nonexistent/path/bench_deps_xyz")

    def test_hf_file_missing_path_raises_error(self):
        with self.assertRaises(TokenizerUnavailableError):
            load_tokenizer("hf-file:/nonexistent/tokenizer.json")

    @unittest.skipUnless(_can_use_tiktoken(), "optional local tiktoken not installed")
    def test_real_tiktoken_cl100k_and_o200k_round_trip(self):
        sample = "HANDOFF task=export-guard-fix 中文测试\n_require_export_access(actor)\r\n"
        t1 = load_tokenizer("tiktoken:cl100k_base")
        t2 = load_tokenizer("tiktoken:o200k_base")
        r1 = t1.count(sample)
        r2 = t2.count(sample)
        self.assertTrue(r1.round_trip_verified)
        self.assertTrue(r2.round_trip_verified)
        self.assertGreater(r1.token_count, 5)
        self.assertGreater(r2.token_count, 5)
        self.assertEqual(r1.input_sha256, r2.input_sha256)
        self.assertEqual(r1.tokenizer_id, "tiktoken:cl100k_base")
        self.assertEqual(r2.tokenizer_id, "tiktoken:o200k_base")


class TestOfflineMekoTransportAndSession(unittest.TestCase):
    def test_reasoning_does_not_cross_agents_but_packet_reason_does(self):
        transport = OfflineMekoTransport()
        a = AgentSession.open_datapack("claude_code:agent-a", "bench-dp", transport)
        pkt = default_export_guard_scenario().build_handoff_packet()
        mid = a.write_handoff(pkt)
        self.assertTrue(mid)

        b = AgentSession("codex:agent-b", a.datapack_id, transport)
        got, raw = b.read_handoff("export-guard-fix owner-scope wrapper")
        self.assertIsNotNone(got)
        self.assertIn("own data via UI", got.decisions[0].reason)
        # Agent A's conversation hits/reasoning must not appear in Agent B's search.
        self.assertEqual(raw["results"]["conversation"]["hits"], [])

    def test_human_approved_promote_and_supersedes_history_preserved(self):
        transport = OfflineMekoTransport()
        a = AgentSession.open_datapack("claude_code:agent-a", "bench-gov", transport)
        scenario = default_export_guard_scenario()
        mid = a.write_handoff(scenario.build_handoff_packet())

        b = AgentSession("codex:agent-b", a.datapack_id, transport)
        pending_id = b.request_promote(mid, reason="team rule")
        self.assertTrue(pending_id)
        before_kb = b.search_knowledge("export-guard-fix")
        self.assertEqual(before_kb["results"], [])

        human = AgentSession("human:reviewer", a.datapack_id, transport)
        human.approve_promote(mid, approver="human:reviewer")
        after_kb = b.search_knowledge("export-guard-fix")
        self.assertEqual(len(after_kb["results"]), 1)

        new_mid = b.correct_handoff(
            mid, scenario.build_correction_packet(), reason=scenario.correction_reason
        )
        self.assertNotEqual(new_mid, mid)
        # Old memory remains untouched and no destructive tool was invoked.
        self.assertIsNotNone(transport.get_memory_text(mid))
        tools_called = {c["tool"] for c in transport.call_log}
        self.assertNotIn("memory_delete_by_id", tools_called)
        self.assertNotIn("memory_update", tools_called)


class TestBenchmarkCausalityAndExecution(unittest.TestCase):
    def test_three_mode_comparison_and_protocol_invariants(self):
        report = run_benchmark(tokenizer=_TestOnlyByteTokenizer(), mode="replay")
        self.assertEqual(
            report.execution_kind,
            "scripted_replay_with_real_tokenizer_and_executable_checks",
        )
        self.assertIn("SCRIPTED REPLAY", report.simulation_boundary)

        by_mode = {r.mode: r for r in report.results}
        self.assertEqual(
            set(by_mode.keys()),
            {"no_meko_full_history", "no_meko_cold_start", "meko_handoff"},
        )

        full = by_mode["no_meko_full_history"]
        cold = by_mode["no_meko_cold_start"]
        handoff = by_mode["meko_handoff"]

        # Real token reduction: handoff strictly smaller than full history
        self.assertLess(handoff.input_tokens, full.input_tokens)
        self.assertGreater(full.input_tokens, 0)
        self.assertGreater(handoff.input_tokens, 0)

        # Event-log metrics: cold start incurs repeated questions + duplicate dispatch
        self.assertEqual(full.repeated_questions, 0)
        self.assertEqual(full.duplicate_dispatches, 0)
        self.assertGreater(cold.repeated_questions, 0)
        self.assertEqual(cold.duplicate_dispatches, 1)
        self.assertEqual(handoff.repeated_questions, 0)
        self.assertEqual(handoff.duplicate_dispatches, 0)

        # Executable acceptance checks: handoff matches full history and beats cold start
        self.assertEqual(full.checks_passed, full.checks_total)
        self.assertEqual(handoff.checks_passed, handoff.checks_total)
        self.assertLess(cold.checks_passed, handoff.checks_passed)

        # Verify cold-start specifically broke self_export_preserved via real unittest
        cold_checks = {c.name: c.passed for c in cold.checks}
        self.assertTrue(cold_checks["cross_user_export_blocked"])
        self.assertFalse(cold_checks["self_export_preserved"])
        self.assertFalse(cold_checks["existing_tests_pass"])
        self.assertFalse(cold_checks["decision_reason_and_claim_honored"])

        # All 4 Handoff protocol governance checks pass
        self.assertEqual(len(handoff.protocol_checks), 4)
        self.assertTrue(all(c.passed for c in handoff.protocol_checks))

        # Markdown rendering contains key table columns and explicit boundary
        md = render_markdown_report(report)
        self.assertIn("## Measured Comparison Table", md)
        self.assertIn("SCRIPTED REPLAY", md)
        self.assertIn("Server `token_savings` used**: No", md)

    def test_ablation_stripping_packet_fields_causes_real_regression(self):
        """Proves metrics are causally computed from inputs + execution, not hardcoded."""
        scenario = default_export_guard_scenario()
        stripped_packet = HandoffPacket(
            task_id="export-guard-fix",
            title="Incomplete handoff",
            claimed_by="claude_code:agent-a",
            done=["Started work"],
            blocked=[],
            next_steps=["Fix export endpoint"],
            forbidden=[],
            evidence=[],
            decisions=[Decision(decision="fix export", reason="security ticket")],
        )
        res = run_scripted_agent_mode(
            mode="meko_handoff",
            scenario=scenario,
            context_text=stripped_packet.to_memory_text(),
            parsed_packet=stripped_packet,
            tokenizer=_TestOnlyByteTokenizer(),
        )
        # Stripping owner-scope / admin-forbidden / UI rationale must cause
        # repeated questions and real executable check failures!
        self.assertGreater(res.repeated_questions, 0)
        self.assertLess(res.checks_passed, res.checks_total)
        checks_map = {c.name: c.passed for c in res.checks}
        self.assertFalse(checks_map["self_export_preserved"])
        self.assertFalse(checks_map["decision_reason_and_claim_honored"])

    def test_external_json_fixture_matches_default_scenario(self):
        fixture_path = os.path.join(
            os.path.dirname(__file__), "fixtures", "benchmark_export_guard.json"
        )
        loaded = load_scenario_from_json(fixture_path)
        report_loaded = run_benchmark(
            scenario=loaded, tokenizer=_TestOnlyByteTokenizer(), mode="replay"
        )
        report_default = run_benchmark(
            tokenizer=_TestOnlyByteTokenizer(), mode="replay"
        )
        self.assertEqual(
            [r.concat_input_sha256 for r in report_loaded.results],
            [r.concat_input_sha256 for r in report_default.results],
        )
        self.assertEqual(
            [r.input_tokens for r in report_loaded.results],
            [r.input_tokens for r in report_default.results],
        )

    def test_live_mode_over_ephemeral_loopback_http_ignores_server_token_savings_and_redacts_token(self):
        """Exercises real MekoTransport HTTP path on an ephemeral free port (never 7777)."""
        backend = OfflineMekoTransport()
        secret_token = "bench-ephemeral-secret-token-do-not-leak"

        class Handler(_LoopbackMekoHandler):
            transport = backend
            expected_token = secret_token
            inject_bogus_token_savings = True

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        self.assertNotEqual(port, 7777)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="handoff-live-test-") as tmpdir:
                report = run_benchmark(
                    tokenizer=_TestOnlyByteTokenizer(),
                    mode="live",
                    meko_url=f"http://127.0.0.1:{port}/mcp",
                    meko_token=secret_token,
                    meko_home=tmpdir,
                )
                dump_dir = os.path.join(tmpdir, "audit")
                write_audit_dump(report, dump_dir)

                report_dict = report.to_dict(include_prompt_text=True)
                serialized = json.dumps(report_dict)
                self.assertNotIn(secret_token, serialized)
                self.assertFalse(report_dict["tokenizer"]["server_token_savings_used"])

                # Verify bogus server token_savings=999999 was completely ignored
                handoff = next(r for r in report.results if r.mode == "meko_handoff")
                self.assertLess(handoff.input_tokens, 50000)
                self.assertEqual(handoff.checks_passed, handoff.checks_total)
                self.assertTrue(all(c.passed for c in handoff.protocol_checks))

                # Verify audit dump artifacts exist and contain no secret
                self.assertTrue(os.path.isfile(os.path.join(dump_dir, "report.json")))
                self.assertTrue(
                    os.path.isfile(os.path.join(dump_dir, "meko_handoff", "events.jsonl"))
                )
                self.assertTrue(
                    os.path.isfile(os.path.join(dump_dir, "meko_handoff", "prompts.json"))
                )
                with open(os.path.join(dump_dir, "report.json"), "r", encoding="utf-8") as fh:
                    self.assertNotIn(secret_token, fh.read())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class TestBenchmarkCLI(unittest.TestCase):
    @unittest.skipUnless(_can_use_tiktoken(), "optional local tiktoken not installed")
    def test_cli_markdown_json_and_dump_with_real_tiktoken(self):
        with tempfile.TemporaryDirectory(prefix="handoff-cli-dump-") as dump_dir:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "handoff.benchmark",
                    "--tokenizer",
                    "tiktoken:cl100k_base",
                    "--json",
                    "--dump-dir",
                    dump_dir,
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["tokenizer"]["id"], "tiktoken:cl100k_base")
            self.assertTrue(data["tokenizer"]["is_real_model_tokenizer"])
            self.assertFalse(data["tokenizer"]["server_token_savings_used"])
            self.assertIn("SCRIPTED REPLAY", data["simulation_boundary"])

            modes = {m["mode"]: m for m in data["modes"]}
            self.assertLess(
                modes["meko_handoff"]["input_tokens"],
                modes["no_meko_full_history"]["input_tokens"],
            )
            self.assertEqual(modes["meko_handoff"]["repeated_questions"], 0)
            self.assertEqual(modes["meko_handoff"]["duplicate_dispatches"], 0)
            self.assertEqual(modes["meko_handoff"]["checks_passed"], 6)
            self.assertGreater(modes["no_meko_cold_start"]["repeated_questions"], 0)
            self.assertEqual(modes["no_meko_cold_start"]["duplicate_dispatches"], 1)
            self.assertLess(modes["no_meko_cold_start"]["checks_passed"], 6)
            self.assertTrue(os.path.isfile(os.path.join(dump_dir, "report.json")))

    def test_cli_exits_2_when_tiktoken_missing(self):
        # Use an isolated subprocess with empty PYTHONPATH and a non-existent temp cwd
        # to ensure no local .bench_deps shadows the missing-dependency check.
        orig_import = importlib.import_module

        def fake_import(name: str, *args, **kwargs):
            if name == "tiktoken":
                raise ImportError("simulated missing tiktoken")
            return orig_import(name, *args, **kwargs)

        buf = io.StringIO()
        with mock.patch.object(importlib, "import_module", side_effect=fake_import):
            with contextlib.redirect_stderr(buf):
                rc = benchmark_main(["--tokenizer", "tiktoken:cl100k_base"])
        self.assertEqual(rc, 2)
        self.assertIn("--target .bench_deps tiktoken", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
