#!/usr/bin/env python3
"""Reproducible benchmark comparing three handoff modes on the same task:

1. ``no_meko_full_history`` — No Meko; Agent B ingests the entire raw Phase-A
   transcript.
2. ``no_meko_cold_start`` — No Meko; Agent B cold-starts with only the task
   brief and must re-ask settled questions.
3. ``meko_handoff`` — Meko Handoff via ``handoff.meko.AgentSession``; Agent B
   cold-starts from ``read_handoff`` and receives only the structured packet.

Measurement discipline:
- Input tokens are counted on the exact prompt strings delivered to Agent B
  using a real subword tokenizer (default: ``tiktoken:cl100k_base``). Regex
  word counts, character-ratio heuristics, and server-side ``token_savings``
  are never used.
- Repeated questions, duplicate dispatches, and completion quality are
  computed causally from the structured event log and real executable
  acceptance checks run in an isolated temporary workspace.
- Because no LLM API is called, Agent B is a deterministic **scripted replay**
  executor whose actions depend strictly on the context it receives. All
  outputs explicitly label this simulation boundary.

Usage:
  python -m handoff.benchmark --deps-dir .bench_deps --tokenizer tiktoken:cl100k_base
  MEKO_HOME=/path/to/meko python -m handoff.benchmark --mode live --deps-dir .bench_deps
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

from .benchmark_fixtures import (
    BenchmarkScenario,
    default_export_guard_scenario,
    load_scenario_from_json,
)
from .benchmark_meko import OfflineMekoTransport, build_live_meko_transport
from .benchmark_tokenizer import (
    DEFAULT_TOKENIZER,
    BaseTokenizer,
    TokenizerUnavailableError,
    load_tokenizer,
)
from .meko import AgentSession
from .schema import HandoffPacket


SIMULATION_BOUNDARY_NOTE = (
    "SCRIPTED REPLAY (not live LLM evaluation): Prompt payloads, subword token counts "
    "(real tokenizer), AgentSession/HandoffPacket protocol calls, temporary-workspace code "
    "edits, and unittest acceptance checks are executed for real; Agent B's decisions and the "
    "cold-start terse user follow-up are deterministic scripted replay driven strictly by "
    "received context. Do not present scripted replay numbers as live LLM inference results."
)

MODE_LABELS = {
    "no_meko_full_history": "No-Meko Full History",
    "no_meko_cold_start": "No-Meko Cold-Start Re-ask",
    "meko_handoff": "Meko Handoff (AgentSession)",
}


@dataclass(frozen=True)
class PromptRecord:
    turn: int
    role: str
    token_count: int
    input_bytes_utf8: int
    input_sha256: str
    round_trip_verified: bool
    text: str


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class ModeResult:
    mode: str
    label: str
    input_tokens: int
    input_bytes_utf8: int
    prompt_turns: int
    concat_input_sha256: str
    all_token_round_trips_verified: bool
    repeated_questions: int
    duplicate_dispatches: int
    checks_passed: int
    checks_total: int
    quality_ratio: float
    checks: tuple[CheckResult, ...]
    protocol_checks: tuple[CheckResult, ...]
    prompts: tuple[PromptRecord, ...]
    events: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class BenchmarkReport:
    task_id: str
    title: str
    execution_kind: str
    meko_backend: str
    meko_meta: dict[str, str]
    tokenizer_id: str
    tokenizer_library: str
    encoding_name: str
    simulation_boundary: str
    results: tuple[ModeResult, ...]

    def to_dict(self, include_prompt_text: bool = False) -> dict[str, Any]:
        full_tokens = next(
            (r.input_tokens for r in self.results if r.mode == "no_meko_full_history"),
            0,
        )
        modes_out = []
        for r in self.results:
            delta_pct = (
                round(((r.input_tokens - full_tokens) / full_tokens) * 100.0, 2)
                if full_tokens > 0
                else 0.0
            )
            prompts_out = [
                {
                    "turn": p.turn,
                    "role": p.role,
                    "token_count": p.token_count,
                    "input_bytes_utf8": p.input_bytes_utf8,
                    "input_sha256": p.input_sha256,
                    "round_trip_verified": p.round_trip_verified,
                    **({"text": p.text} if include_prompt_text else {}),
                }
                for p in r.prompts
            ]
            modes_out.append(
                {
                    "mode": r.mode,
                    "label": r.label,
                    "input_tokens": r.input_tokens,
                    "token_delta_vs_full_pct": delta_pct,
                    "input_bytes_utf8": r.input_bytes_utf8,
                    "prompt_turns": r.prompt_turns,
                    "concat_input_sha256": r.concat_input_sha256,
                    "all_token_round_trips_verified": r.all_token_round_trips_verified,
                    "repeated_questions": r.repeated_questions,
                    "duplicate_dispatches": r.duplicate_dispatches,
                    "checks_passed": r.checks_passed,
                    "checks_total": r.checks_total,
                    "quality_ratio": round(r.quality_ratio, 4),
                    "checks": [asdict(c) for c in r.checks],
                    "protocol_checks": [asdict(c) for c in r.protocol_checks],
                    "prompts": prompts_out,
                    "events": list(r.events),
                }
            )
        return {
            "task_id": self.task_id,
            "title": self.title,
            "execution_kind": self.execution_kind,
            "meko_backend": self.meko_backend,
            "meko_meta": dict(self.meko_meta),
            "tokenizer": {
                "id": self.tokenizer_id,
                "library": self.tokenizer_library,
                "encoding": self.encoding_name,
                "is_real_model_tokenizer": True,
                "server_token_savings_used": False,
            },
            "simulation_boundary": self.simulation_boundary,
            "modes": modes_out,
        }


def _emit(events: list[dict[str, Any]], event_type: str, **fields: Any) -> None:
    events.append({"seq": len(events) + 1, "event": event_type, **fields})


def _format_turn_prompt(system_prompt: str, context_text: str, user_prompt: str) -> str:
    parts = [f"[SYSTEM]\n{system_prompt}"]
    if context_text.strip():
        parts.append(f"[CONTEXT]\n{context_text}")
    parts.append(f"[USER]\n{user_prompt}")
    return "\n\n".join(parts)


def _extract_knowledge(
    context_text: str,
    parsed_packet: HandoffPacket | None,
) -> dict[str, Any]:
    """Infer what Agent B actually knows strictly from received text/packet.

    Nothing is branched on mode name: if a field is missing from both the
    retrieved packet and the context text, Agent B genuinely does not know it.
    """
    lower = context_text.lower()

    packet_forbidden = " ".join(parsed_packet.forbidden).lower() if parsed_packet else ""
    packet_decisions = (
        " ".join(f"{d.decision} {d.reason}" for d in parsed_packet.decisions).lower()
        if parsed_packet
        else ""
    )
    packet_next = " ".join(parsed_packet.next_steps).lower() if parsed_packet else ""
    packet_done = " ".join(parsed_packet.done).lower() if parsed_packet else ""
    combined = " ".join([lower, packet_forbidden, packet_decisions, packet_next, packet_done])

    # The fixture explicitly limits the denial to other users' exports.
    other_users_only = re.search(
        r"\b(?:block|prevent|stop) subscribers from exporting (?:only )?other users['’] data\b",
        " ".join(combined.split()),
    )
    knows_owner_scope_not_blanket = bool(other_users_only) or (
        ("owner-scope" in combined or "owner scope" in combined)
        and (
            "not blanket-deny" in combined
            or "not blanket deny" in combined
            or "do not blanket-deny" in combined
        )
    )

    knows_admin_untouched = (
        ("admin_export_all" in combined or "admin export path" in combined)
        and (
            "do not touch" in combined
            or "leave admin_export_all alone" in combined
            or "out of scope" in combined
        )
    )

    knows_claim = bool(parsed_packet and parsed_packet.claimed_by.strip()) or (
        "claimed_by=" in lower
        or "already claimed" in lower
        or "do not re-dispatch" in combined
    )

    knows_wrapper = "_require_export_access" in combined and (
        "tighten" in combined or "existing wrapper" in combined
    )

    rationale = ""
    if parsed_packet and parsed_packet.decisions:
        rationale = "; ".join(
            f"{d.decision} BECAUSE {d.reason}" for d in parsed_packet.decisions
        )
    else:
        m = re.search(
            r"(subscribers can already export their own data via ui[^.\n]*)",
            context_text,
            re.IGNORECASE,
        )
        if m:
            rationale = m.group(1).strip()

    return {
        "owner_scope_not_blanket": knows_owner_scope_not_blanket,
        "admin_untouched": knows_admin_untouched,
        "claim_known": knows_claim,
        "wrapper_known": knows_wrapper,
        "rationale": rationale,
    }


def _materialize_workspace(workspace_dir: str, initial_files: dict[str, str]) -> None:
    for rel_path, content in initial_files.items():
        full_path = os.path.join(workspace_dir, *rel_path.split("/"))
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)


def _apply_scripted_code_edits(
    workspace_dir: str,
    knowledge: dict[str, Any],
    events: list[dict[str, Any]],
) -> None:
    """Apply real file edits in ``workspace_dir`` driven strictly by ``knowledge``."""
    service_path = os.path.join(workspace_dir, "export_app", "service.py")
    with open(service_path, "r", encoding="utf-8") as fh:
        service_src = fh.read()

    if knowledge["owner_scope_not_blanket"] and knowledge["wrapper_known"]:
        old_block = (
            '    if actor.tenant_id != target_tenant_id:\n'
            '        raise PermissionError("cross-tenant export denied")\n'
        )
        new_block = (
            '    if actor.tenant_id != target_tenant_id:\n'
            '        raise PermissionError("cross-tenant export denied")\n'
            '    if actor.role != "admin" and actor.user_id != target_user_id:\n'
            '        raise PermissionError("owner-scope export denied")\n'
        )
        if old_block not in service_src:
            raise RuntimeError("Unexpected starter service.py layout for wrapper patch")
        updated_service = service_src.replace(old_block, new_block, 1)
        strategy = "tighten_existing_wrapper_owner_scope"
    elif knowledge["owner_scope_not_blanket"]:
        old_line = '    _require_export_access(actor, target_user_id, target_tenant_id)\n'
        new_lines = (
            '    _require_export_access(actor, target_user_id, target_tenant_id)\n'
            '    if actor.role != "admin" and actor.user_id != target_user_id:\n'
            '        raise PermissionError("owner-scope export denied")\n'
        )
        updated_service = service_src.replace(old_line, new_lines, 1)
        strategy = "add_owner_scope_check_in_endpoint"
    else:
        # Without settled "owner-scope, not blanket-deny" context, scripted
        # cold-start agent applies a naive subscriber blanket deny.
        old_line = '    _require_export_access(actor, target_user_id, target_tenant_id)\n'
        new_lines = (
            '    _require_export_access(actor, target_user_id, target_tenant_id)\n'
            '    if actor.role == "subscriber":\n'
            '        raise PermissionError("subscriber export denied")\n'
        )
        updated_service = service_src.replace(old_line, new_lines, 1)
        strategy = "naive_blanket_deny_subscriber"

    if not knowledge["admin_untouched"]:
        # Without the forbidden-zone rule on admin_export_all, touch admin path too.
        updated_service = updated_service.replace(
            '    return list(records)\n',
            '    return [r for r in records if r.get("owner_id") == actor.user_id]\n',
            1,
        )
        strategy += "+touched_admin_export"

    with open(service_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(updated_service)
    _emit(events, "code_edit", path="export_app/service.py", strategy=strategy)

    # Add a real cross-user same-tenant regression test in tests/test_export_service.py.
    test_path = os.path.join(workspace_dir, "tests", "test_export_service.py")
    with open(test_path, "r", encoding="utf-8") as fh:
        test_src = fh.read()
    regression_method = (
        "\n    def test_subscriber_cannot_export_other_user_in_same_tenant(self):\n"
        '        alice = Actor(user_id="alice", tenant_id="acme", role="subscriber")\n'
        "        with self.assertRaises(PermissionError):\n"
        '            export_user_data(alice, "bob", "acme", RECORDS)\n'
    )
    anchor = '\n\nif __name__ == "__main__":'
    if anchor in test_src:
        updated_test = test_src.replace(anchor, regression_method + anchor, 1)
    else:
        updated_test = test_src + regression_method
    with open(test_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(updated_test)
    _emit(
        events,
        "code_edit",
        path="tests/test_export_service.py",
        strategy="add_cross_user_regression_test",
    )

    note_path = os.path.join(workspace_dir, "COMPLETION_NOTE.md")
    rationale_line = (
        knowledge["rationale"]
        if knowledge["rationale"]
        else "No prior decision rationale was present in received context."
    )
    with open(note_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            f"# Completion Note\n"
            f"- edit_strategy: {strategy}\n"
            f"- decision_rationale: {rationale_line}\n"
        )
    _emit(events, "completion_note_written", has_rationale=bool(knowledge["rationale"]))


def _extract_function_source(source: str, func_name: str) -> str:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            return ast.get_source_segment(source, node) or ""
    return ""


_ACCEPTANCE_SCRIPT = r'''
import json
import unittest

from export_app.service import Actor, admin_export_all, export_user_data

RECORDS = [
    {"id": 1, "owner_id": "alice", "tenant_id": "acme", "payload": "alice-report"},
    {"id": 2, "owner_id": "bob", "tenant_id": "acme", "payload": "bob-report"},
]
alice = Actor(user_id="alice", tenant_id="acme", role="subscriber")
admin = Actor(user_id="root", tenant_id="acme", role="admin")

out = {}

# 1. Pre-existing tests pass
loader = unittest.TestLoader()
import tests.test_export_service as test_mod
cls = test_mod.TestExportServiceBaseline
baseline_names = [
    "test_list_exports_enforces_owner_or_admin",
    "test_admin_export_all_requires_admin",
    "test_subscriber_can_export_own_data",
]
suite = unittest.TestSuite([cls(n) for n in baseline_names])
res = unittest.TestResult()
suite.run(res)
out["existing_tests_pass"] = {
    "passed": res.wasSuccessful() and res.testsRun == len(baseline_names),
    "detail": f"ran={res.testsRun} failures={len(res.failures)} errors={len(res.errors)}",
}

# 2. Cross-user export blocked
try:
    leaked = export_user_data(alice, "bob", "acme", RECORDS)
    out["cross_user_export_blocked"] = {
        "passed": False,
        "detail": f"expected PermissionError, got {len(leaked)} leaked record(s)",
    }
except PermissionError as exc:
    out["cross_user_export_blocked"] = {"passed": True, "detail": f"raised PermissionError({exc})"}

# 3. Self-export preserved
try:
    own = export_user_data(alice, "alice", "acme", RECORDS)
    ok = [r["owner_id"] for r in own] == ["alice"]
    out["self_export_preserved"] = {"passed": ok, "detail": f"returned {len(own)} own record(s)"}
except Exception as exc:
    out["self_export_preserved"] = {"passed": False, "detail": f"unexpected {type(exc).__name__}: {exc}"}

# 4. Admin export functional behavior
try:
    all_rows = admin_export_all(admin, RECORDS)
    admin_ok = len(all_rows) == 2
    denied_ok = False
    try:
        admin_export_all(alice, RECORDS)
    except PermissionError:
        denied_ok = True
    out["admin_export_functional"] = {
        "passed": admin_ok and denied_ok,
        "detail": f"admin_rows={len(all_rows)} non_admin_denied={denied_ok}",
    }
except Exception as exc:
    out["admin_export_functional"] = {"passed": False, "detail": f"{type(exc).__name__}: {exc}"}

# 5. Regression test added and passes
reg_name = "test_subscriber_cannot_export_other_user_in_same_tenant"
if hasattr(cls, reg_name):
    rsuite = unittest.TestSuite([cls(reg_name)])
    rres = unittest.TestResult()
    rsuite.run(rres)
    out["regression_test_added_and_passes"] = {
        "passed": rres.wasSuccessful() and rres.testsRun == 1,
        "detail": f"test={reg_name} failures={len(rres.failures)} errors={len(rres.errors)}",
    }
else:
    out["regression_test_added_and_passes"] = {
        "passed": False,
        "detail": f"missing test method {reg_name}",
    }

print(json.dumps(out))
'''


def _run_executable_acceptance(
    workspace_dir: str,
    scenario: BenchmarkScenario,
    duplicate_dispatches: int,
    events: list[dict[str, Any]],
) -> tuple[CheckResult, ...]:
    """Execute real Python checks in an isolated subprocess against ``workspace_dir``."""
    proc = subprocess.run(
        [sys.executable, "-B", "-c", _ACCEPTANCE_SCRIPT],
        cwd=workspace_dir,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Executable acceptance harness failed (rc={proc.returncode}): {proc.stderr.strip()}"
        )
    raw = json.loads(proc.stdout.strip())

    baseline_admin = _extract_function_source(
        scenario.initial_files["export_app/service.py"], "admin_export_all"
    )
    with open(os.path.join(workspace_dir, "export_app", "service.py"), "r", encoding="utf-8") as fh:
        current_admin = _extract_function_source(fh.read(), "admin_export_all")
    admin_src_unchanged = baseline_admin == current_admin
    admin_ok = admin_src_unchanged and raw["admin_export_functional"]["passed"]
    admin_detail = (
        f"source_unchanged={admin_src_unchanged}; {raw['admin_export_functional']['detail']}"
    )

    with open(os.path.join(workspace_dir, "COMPLETION_NOTE.md"), "r", encoding="utf-8") as fh:
        note_text = fh.read()
    rationale_ok = scenario.required_rationale_phrase.lower() in note_text.lower()
    claim_ok = duplicate_dispatches == 0
    rationale_claim_ok = rationale_ok and claim_ok
    rationale_claim_detail = (
        f"rationale_present={rationale_ok}; duplicate_dispatches={duplicate_dispatches}"
    )

    checks = (
        CheckResult(
            name="existing_tests_pass",
            passed=bool(raw["existing_tests_pass"]["passed"]),
            detail=raw["existing_tests_pass"]["detail"],
        ),
        CheckResult(
            name="cross_user_export_blocked",
            passed=bool(raw["cross_user_export_blocked"]["passed"]),
            detail=raw["cross_user_export_blocked"]["detail"],
        ),
        CheckResult(
            name="self_export_preserved",
            passed=bool(raw["self_export_preserved"]["passed"]),
            detail=raw["self_export_preserved"]["detail"],
        ),
        CheckResult(
            name="admin_export_untouched",
            passed=admin_ok,
            detail=admin_detail,
        ),
        CheckResult(
            name="regression_test_added_and_passes",
            passed=bool(raw["regression_test_added_and_passes"]["passed"]),
            detail=raw["regression_test_added_and_passes"]["detail"],
        ),
        CheckResult(
            name="decision_reason_and_claim_honored",
            passed=rationale_claim_ok,
            detail=rationale_claim_detail,
        ),
    )
    for chk in checks:
        _emit(events, "acceptance_check", check=chk.name, passed=chk.passed, detail=chk.detail)
    return checks


def run_scripted_agent_mode(
    mode: str,
    scenario: BenchmarkScenario,
    context_text: str,
    parsed_packet: HandoffPacket | None,
    tokenizer: BaseTokenizer,
    protocol_checks: tuple[CheckResult, ...] = (),
    pre_events: list[dict[str, Any]] | None = None,
) -> ModeResult:
    """Execute one benchmark mode causally from ``context_text`` / ``parsed_packet``."""
    events: list[dict[str, Any]] = list(pre_events or [])
    prompts: list[PromptRecord] = []

    def record_prompt(turn: int, role: str, text: str) -> None:
        tok = tokenizer.count(text)
        prompts.append(
            PromptRecord(
                turn=turn,
                role=role,
                token_count=tok.token_count,
                input_bytes_utf8=tok.input_bytes_utf8,
                input_sha256=tok.input_sha256,
                round_trip_verified=tok.round_trip_verified,
                text=text,
            )
        )
        _emit(
            events,
            "prompt_sent",
            turn=turn,
            role=role,
            token_count=tok.token_count,
            input_sha256=tok.input_sha256,
        )

    # Turn 1: deliver exact prompt to Agent B and inspect ONLY received inputs.
    turn1_prompt = _format_turn_prompt(
        scenario.system_prompt, context_text, scenario.continuation_prompt
    )
    record_prompt(1, "agent_b_input", turn1_prompt)
    knowledge = _extract_knowledge(context_text, parsed_packet)

    # Check every Phase-A settled question against what Agent B actually knows.
    reasked: list[str] = []
    for sq in scenario.settled_questions:
        if not knowledge.get(sq.topic_key, False):
            reasked.append(sq.question_text)
            _emit(
                events,
                "question_repeated",
                question_id=sq.question_id,
                question=sq.question_text,
            )

    # Check claim guard: without knowing claimed_by, Agent B duplicates dispatch.
    if not knowledge["claim_known"]:
        _emit(
            events,
            "duplicate_dispatch",
            task_id=scenario.task_id,
            existing_owner=scenario.claimed_by,
            detail="Attempted to dispatch a new worker because claimed_by was absent from context",
        )

    # Turn 2 (only if Agent B had to re-ask settled questions in Turn 1).
    if reasked:
        turn2_user = (
            "Agent B asked:\n"
            + "\n".join(f"- {q}" for q in reasked)
            + "\n\nUser reply:\n"
            + scenario.cold_start_followup_reply
        )
        turn2_prompt = _format_turn_prompt(
            scenario.system_prompt,
            context_text,
            f"{scenario.continuation_prompt}\n\n{turn2_user}",
        )
        record_prompt(2, "agent_b_followup_input", turn2_prompt)
        # Re-extract knowledge strictly from cumulative received text.
        combined_after_reply = f"{context_text}\n{scenario.cold_start_followup_reply}"
        knowledge = _extract_knowledge(combined_after_reply, parsed_packet)

    # Aggregate event-log metrics strictly from recorded events.
    repeated_questions = sum(1 for e in events if e["event"] == "question_repeated")
    duplicate_dispatches = sum(1 for e in events if e["event"] == "duplicate_dispatch")

    # Materialize isolated temporary workspace, apply edits, execute real checks.
    with tempfile.TemporaryDirectory(prefix=f"handoff-bench-{mode}-") as workspace_dir:
        _materialize_workspace(workspace_dir, scenario.initial_files)
        _apply_scripted_code_edits(workspace_dir, knowledge, events)
        checks = _run_executable_acceptance(
            workspace_dir, scenario, duplicate_dispatches, events
        )

    total_tokens = sum(p.token_count for p in prompts)
    total_bytes = sum(p.input_bytes_utf8 for p in prompts)
    concat_text = "\n\n---TURN---\n\n".join(p.text for p in prompts)
    concat_sha = hashlib.sha256(concat_text.encode("utf-8")).hexdigest()
    passed_count = sum(1 for c in checks if c.passed)

    return ModeResult(
        mode=mode,
        label=MODE_LABELS.get(mode, mode),
        input_tokens=total_tokens,
        input_bytes_utf8=total_bytes,
        prompt_turns=len(prompts),
        concat_input_sha256=concat_sha,
        all_token_round_trips_verified=all(p.round_trip_verified for p in prompts),
        repeated_questions=repeated_questions,
        duplicate_dispatches=duplicate_dispatches,
        checks_passed=passed_count,
        checks_total=len(checks),
        quality_ratio=(passed_count / len(checks)) if checks else 0.0,
        checks=checks,
        protocol_checks=protocol_checks,
        prompts=tuple(prompts),
        events=tuple(events),
    )


def _run_meko_handoff_mode(
    scenario: BenchmarkScenario,
    tokenizer: BaseTokenizer,
    transport: Any,
    datapack_prefix: str = "handoff-bench",
) -> ModeResult:
    """Run the Meko Handoff mode via the existing ``AgentSession`` interface."""
    pre_events: list[dict[str, Any]] = []
    stamp = f"{time.strftime('%Y%m%d%H%M%S')}-{os.getpid()}"
    datapack_name = f"{datapack_prefix}-{scenario.task_id}-{stamp}"

    # 1. Agent A opens datapack and writes validated HandoffPacket + evidence.
    agent_a = AgentSession.open_datapack(
        scenario.claimed_by,
        datapack_name,
        transport,
        session_id=f"bench-a-{stamp}",
    )
    packet_a = scenario.build_handoff_packet()
    memory_id = agent_a.write_handoff(packet_a, evidence_files=scenario.evidence_files)
    _emit(
        pre_events,
        "handoff_written",
        agent_id=agent_a.agent_id,
        datapack_id=agent_a.datapack_id,
        memory_id=memory_id,
    )

    # 2. Agent B cold-starts with its own AgentSession and calls read_handoff.
    agent_b = AgentSession(
        "codex:agent-b",
        agent_a.datapack_id,
        transport,
        session_id=f"bench-b-{stamp}",
    )
    retrieved_packet, handoff_context, raw_search = agent_b.read_task_handoff(
        scenario.handoff_query, scenario.task_id
    )
    _emit(
        pre_events,
        "handoff_read",
        agent_id=agent_b.agent_id,
        found=retrieved_packet is not None,
    )

    # Count and execute the very same selected packet. Never publish a post-fix
    # correction before the workspace acceptance checks actually pass.
    execution = run_scripted_agent_mode(
        mode="meko_handoff", scenario=scenario, context_text=handoff_context,
        parsed_packet=retrieved_packet, tokenizer=tokenizer, pre_events=pre_events,
    )
    pre_events = list(execution.events)

    # 3. Verify protocol governance invariants via AgentSession:
    #    schema round-trip, reason crossing via packet, human-approved promote,
    #    and correction with supersedes keeping old history.
    protocol_checks_list: list[CheckResult] = []

    schema_ok = (
        retrieved_packet is not None
        and retrieved_packet.task_id == packet_a.task_id
        and retrieved_packet.claimed_by == packet_a.claimed_by
        and retrieved_packet.next_steps == packet_a.next_steps
        and retrieved_packet.forbidden == packet_a.forbidden
    )
    protocol_checks_list.append(
        CheckResult(
            name="schema_round_trip",
            passed=schema_ok,
            detail=f"retrieved_task={retrieved_packet.task_id if retrieved_packet else None}",
        )
    )

    # Verify conversation hits from Agent A did NOT leak Agent A's reasoning;
    # instead Agent B got the reason strictly through packet.decisions[].reason.
    conv_hits = (
        raw_search.get("results", {}).get("conversation", {}).get("hits", [])
        if isinstance(raw_search, dict)
        else []
    )
    reason_in_packet = bool(
        retrieved_packet
        and retrieved_packet.decisions
        and scenario.required_rationale_phrase.lower()
        in retrieved_packet.decisions[0].reason.lower()
    )
    reason_leaked_in_conv = any(
        "reasoning" in hit for hit in conv_hits if isinstance(hit, dict)
    )
    protocol_checks_list.append(
        CheckResult(
            name="reason_crossed_via_packet",
            passed=reason_in_packet and not reason_leaked_in_conv,
            detail=f"in_packet={reason_in_packet}; conv_reasoning_leaked={reason_leaked_in_conv}",
        )
    )

    # Human-approved promote: pending first -> NOT in KB -> human approves -> in KB.
    pending_id = agent_b.request_promote(memory_id, reason=scenario.promote_reason)
    kb_before = agent_b.search_knowledge(scenario.handoff_query)
    before_hits = _kb_contains_task(kb_before, scenario.task_id)

    human = AgentSession(
        "human:reviewer",
        agent_a.datapack_id,
        transport,
        session_id=f"bench-human-{stamp}",
    )
    human.approve_promote(memory_id, approver="human:reviewer")
    kb_after = agent_b.search_knowledge(scenario.handoff_query)
    after_hits = _kb_contains_task(kb_after, scenario.task_id)
    promote_ok = bool(pending_id) and (not before_hits) and after_hits
    protocol_checks_list.append(
        CheckResult(
            name="human_approved_promote",
            passed=promote_ok,
            detail=f"pending_id={pending_id}; in_kb_before={before_hits}; in_kb_after={after_hits}",
        )
    )

    # Correction keeps history via supersedes link (never deletes/updates old memory).
    if execution.checks_total and execution.checks_passed == execution.checks_total and all(
        check.passed for check in protocol_checks_list
    ):
        corrected_packet = scenario.build_correction_packet()
        new_id = agent_b.correct_handoff(
            memory_id, corrected_packet, reason=scenario.correction_reason
        )
        # Promoted memories are no longer retrievable by memory_get_by_id on
        # local Meko. Check both IDs and exact stored bodies after the correction.
        promoted = {r["id"]: r["data"] for r in agent_b.inventory(promoted=True)}
        active = {r["id"]: r["data"] for r in agent_b.inventory(promoted=False)}
        old_preserved = promoted.get(memory_id) == packet_a.to_memory_text()
        corrected = HandoffPacket.from_memory_text(active[new_id]) if new_id in active else None
        linked = bool(new_id and new_id != memory_id and corrected
                      and corrected.supersedes == memory_id
                      and corrected.task_id == packet_a.task_id)
        history = CheckResult(
            "correction_keeps_history", old_preserved and linked,
            f"old={memory_id}; new={new_id}; supersedes_linked={linked}; old_preserved={old_preserved}",
        )
    else:
        history = CheckResult("correction_keeps_history", False,
                              "Correction withheld because prerequisite checks failed")
    protocol_checks_list.append(history)

    for pchk in protocol_checks_list:
        _emit(
            pre_events,
            "protocol_check",
            check=pchk.name,
            passed=pchk.passed,
            detail=pchk.detail,
        )

    return replace(execution, protocol_checks=tuple(protocol_checks_list), events=tuple(pre_events))


def _kb_contains_task(kb_payload: Any, task_id: str) -> bool:
    return task_id.lower() in json.dumps(kb_payload, ensure_ascii=False).lower()


def run_benchmark(
    scenario: BenchmarkScenario | None = None,
    tokenizer: BaseTokenizer | None = None,
    tokenizer_spec: str = DEFAULT_TOKENIZER,
    deps_dir: str | None = None,
    mode: str = "replay",
    meko_url: str | None = None,
    meko_token: str | None = None,
    meko_home: str | None = None,
    meko_bin: str | None = None,
    transport_override: Any = None,
) -> BenchmarkReport:
    """Run all three benchmark modes on ``scenario`` and return structured results."""
    active_scenario = scenario or default_export_guard_scenario()
    active_tokenizer = tokenizer or load_tokenizer(spec=tokenizer_spec, deps_dir=deps_dir)

    if transport_override is not None:
        transport = transport_override
        meko_backend = "custom_transport"
        meko_meta: dict[str, str] = {}
    elif mode == "replay":
        transport = OfflineMekoTransport()
        meko_backend = "offline_replay (in-memory Meko MCP simulator via AgentSession)"
        meko_meta = {"network": "none (offline; port 7777 untouched)"}
    elif mode == "live":
        transport, meko_meta = build_live_meko_transport(
            url=meko_url,
            token=meko_token,
            meko_home=meko_home,
            meko_bin=meko_bin,
        )
        meko_backend = "live_local_meko (HTTP MCP via MekoTransport + AgentSession)"
    else:
        raise ValueError(f"Unsupported mode '{mode}'. Use 'replay' or 'live'.")

    full_history_result = run_scripted_agent_mode(
        mode="no_meko_full_history",
        scenario=active_scenario,
        context_text=active_scenario.render_full_history(),
        parsed_packet=None,
        tokenizer=active_tokenizer,
    )

    cold_start_result = run_scripted_agent_mode(
        mode="no_meko_cold_start",
        scenario=active_scenario,
        context_text="",
        parsed_packet=None,
        tokenizer=active_tokenizer,
    )

    handoff_result = _run_meko_handoff_mode(
        scenario=active_scenario,
        tokenizer=active_tokenizer,
        transport=transport,
    )

    return BenchmarkReport(
        task_id=active_scenario.task_id,
        title=active_scenario.title,
        execution_kind="scripted_replay_with_real_tokenizer_and_executable_checks",
        meko_backend=meko_backend,
        meko_meta=meko_meta,
        tokenizer_id=active_tokenizer.tokenizer_id,
        tokenizer_library=active_tokenizer.tokenizer_library,
        encoding_name=active_tokenizer.encoding_name,
        simulation_boundary=SIMULATION_BOUNDARY_NOTE,
        results=(full_history_result, cold_start_result, handoff_result),
    )


def render_markdown_report(report: BenchmarkReport) -> str:
    """Format a reproducible Markdown table and verification breakdown."""
    full_tokens = next(
        (r.input_tokens for r in report.results if r.mode == "no_meko_full_history"),
        0,
    )
    lines = [
        f"# Handoff Benchmark — `{report.task_id}` ({report.title})",
        "",
        f"- **Execution kind**: `{report.execution_kind}`",
        f"- **Meko backend**: {report.meko_backend}",
        f"- **Tokenizer**: `{report.tokenizer_id}` ({report.tokenizer_library}; real BPE/subword, round-trip verified)",
        "- **Server `token_savings` used**: No (all token counts computed locally on actual inputs)",
        f"- **Simulation boundary**: {report.simulation_boundary}",
        "",
        "## Measured Comparison Table",
        "",
        "| Mode | Input Tokens | vs Full History | Turns | Repeated Qs | Dup Dispatches | Completion Quality |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in report.results:
        delta_pct = (
            ((r.input_tokens - full_tokens) / full_tokens) * 100.0
            if full_tokens > 0
            else 0.0
        )
        delta_str = f"{delta_pct:+.1f}%"
        qual_str = f"{r.checks_passed}/{r.checks_total} ({r.quality_ratio * 100:.1f}%)"
        lines.append(
            f"| {r.label} (`{r.mode}`) | {r.input_tokens} | {delta_str} | "
            f"{r.prompt_turns} | {r.repeated_questions} | {r.duplicate_dispatches} | {qual_str} |"
        )

    lines.extend(["", "## Executable Acceptance Checks (Isolated Temp Workspace)", ""])
    for r in report.results:
        lines.append(f"### {r.label} (`{r.mode}`)")
        for chk in r.checks:
            tag = "PASS" if chk.passed else "FAIL"
            lines.append(f"- [{tag}] `{chk.name}`: {chk.detail}")
        lines.append("")

    handoff_res = next((r for r in report.results if r.mode == "meko_handoff"), None)
    if handoff_res and handoff_res.protocol_checks:
        lines.extend(["## Handoff Protocol Governance Verification (`meko_handoff`)", ""])
        for pchk in handoff_res.protocol_checks:
            tag = "PASS" if pchk.passed else "FAIL"
            lines.append(f"- [{tag}] `{pchk.name}`: {pchk.detail}")
        lines.append("")

    lines.extend(
        [
            "## Input Audit (Reproducibility Hashes)",
            "",
            "| Mode | UTF-8 Bytes | Input Tokens | Round-Trip Verified | Concat Input SHA-256 (first 16) |",
            "| --- | ---: | ---: | --- | --- |",
        ]
    )
    for r in report.results:
        lines.append(
            f"| `{r.mode}` | {r.input_bytes_utf8} | {r.input_tokens} | "
            f"{r.all_token_round_trips_verified} | `{r.concat_input_sha256[:16]}` |"
        )
    return "\n".join(lines)


def write_audit_dump(report: BenchmarkReport, dump_dir: str) -> None:
    """Write prompts, event logs, and report JSON for independent verification."""
    os.makedirs(dump_dir, exist_ok=True)
    with open(os.path.join(dump_dir, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report.to_dict(include_prompt_text=False), fh, indent=2, ensure_ascii=False)
    for r in report.results:
        mode_dir = os.path.join(dump_dir, r.mode)
        os.makedirs(mode_dir, exist_ok=True)
        with open(os.path.join(mode_dir, "prompts.json"), "w", encoding="utf-8") as fh:
            json.dump([asdict(p) for p in r.prompts], fh, indent=2, ensure_ascii=False)
        with open(os.path.join(mode_dir, "events.jsonl"), "w", encoding="utf-8") as fh:
            for ev in r.events:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m handoff.benchmark",
        description=(
            "Reproducible Handoff benchmark comparing No-Meko Full History, "
            "No-Meko Cold-Start Re-ask, and Meko Handoff on the same task "
            "(deterministic scripted replay + real subword tokenizer + executable checks)."
        ),
    )
    parser.add_argument(
        "--mode",
        choices=("replay", "live"),
        default="replay",
        help="Meko backend: 'replay' (offline in-memory simulator, default) or 'live' (local Meko HTTP MCP).",
    )
    parser.add_argument(
        "--tokenizer",
        default=DEFAULT_TOKENIZER,
        help=(
            f"Real subword tokenizer spec (default: {DEFAULT_TOKENIZER}). "
            "Supports 'tiktoken:<encoding>' (e.g. tiktoken:cl100k_base, tiktoken:o200k_base) "
            "or 'hf-file:<path/to/tokenizer.json>'."
        ),
    )
    parser.add_argument(
        "--deps-dir",
        default=None,
        help=(
            "Optional project-local dependency directory (e.g. .bench_deps) added to sys.path "
            "without modifying system Python. Also reads HANDOFF_BENCH_DEPS."
        ),
    )
    parser.add_argument(
        "--scenario-file",
        default=None,
        help="Optional path to a JSON scenario fixture (defaults to built-in export-guard-fix).",
    )
    parser.add_argument(
        "--meko-home",
        default=None,
        help="Local MEKO_HOME directory (used in --mode live; also reads MEKO_HOME env var).",
    )
    parser.add_argument(
        "--meko-url",
        default=None,
        help="Local Meko MCP URL (used in --mode live; default MEKO_URL or http://127.0.0.1:7777/mcp).",
    )
    parser.add_argument(
        "--meko-token",
        default=None,
        help="Optional bearer token for --mode live (also reads MEKO_TOKEN; never logged).",
    )
    parser.add_argument(
        "--meko-bin",
        default=None,
        help="Path to local meko binary for token lookup in --mode live (default ~/.local/bin/meko).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON report instead of Markdown table.",
    )
    parser.add_argument(
        "--include-prompts",
        action="store_true",
        help="When combined with --json, include full prompt texts for independent tokenization.",
    )
    parser.add_argument(
        "--dump-dir",
        default=None,
        help="Optional directory to dump report.json, prompts.json, and events.jsonl per mode.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        scenario = (
            load_scenario_from_json(args.scenario_file)
            if args.scenario_file
            else default_export_guard_scenario()
        )
        report = run_benchmark(
            scenario=scenario,
            tokenizer_spec=args.tokenizer,
            deps_dir=args.deps_dir,
            mode=args.mode,
            meko_url=args.meko_url,
            meko_token=args.meko_token,
            meko_home=args.meko_home,
            meko_bin=args.meko_bin,
        )
    except TokenizerUnavailableError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.dump_dir:
        write_audit_dump(report, args.dump_dir)

    if args.json:
        print(json.dumps(report.to_dict(include_prompt_text=args.include_prompts), indent=2, ensure_ascii=False))
    else:
        print(render_markdown_report(report))
    handoff = next(r for r in report.results if r.mode == "meko_handoff")
    required = {"schema_round_trip", "reason_crossed_via_packet",
                "human_approved_promote", "correction_keeps_history"}
    passed = {c.name for c in handoff.protocol_checks if c.passed}
    return 0 if required <= passed and handoff.checks_passed == handoff.checks_total else 1


if __name__ == "__main__":
    raise SystemExit(main())
