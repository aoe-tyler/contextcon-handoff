"""Canonical benchmark scenario fixtures and JSON loader for Handoff benchmark.

The default scenario (``export-guard-fix``) mirrors ``handoff/demo.py`` and
provides:
- A realistic multi-turn Phase-A investigation transcript (for No-Meko Full
  History baseline).
- The settled questions and claim decisions made during Phase A.
- A self-contained starter Python codebase materialized into a temporary
  directory per mode for real executable acceptance testing.
- The structured ``HandoffPacket``, evidence artifact, and correction packet
  for the Meko Handoff mode.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from typing import Any

from .schema import Decision, HandoffPacket


@dataclass(frozen=True)
class TranscriptTurn:
    role: str       # "user" | "assistant" | "tool"
    speaker: str
    content: str


@dataclass(frozen=True)
class SettledQuestion:
    question_id: str
    question_text: str
    settled_answer: str
    topic_key: str


@dataclass(frozen=True)
class BenchmarkScenario:
    task_id: str
    title: str
    claimed_by: str
    system_prompt: str
    continuation_prompt: str
    cold_start_followup_reply: str
    phase_a_transcript: tuple[TranscriptTurn, ...]
    settled_questions: tuple[SettledQuestion, ...]
    handoff_packet_data: dict[str, Any]
    evidence_files: dict[str, str]
    correction_packet_data: dict[str, Any]
    correction_reason: str
    handoff_query: str
    promote_reason: str
    required_rationale_phrase: str
    initial_files: dict[str, str]

    def build_handoff_packet(self) -> HandoffPacket:
        return _packet_from_dict(self.handoff_packet_data)

    def build_correction_packet(self) -> HandoffPacket:
        return _packet_from_dict(self.correction_packet_data)

    def render_full_history(self) -> str:
        blocks = ["=== PHASE A FULL CONVERSATION TRANSCRIPT ==="]
        for idx, turn in enumerate(self.phase_a_transcript, start=1):
            blocks.append(f"[Turn {idx} | {turn.role} | {turn.speaker}]\n{turn.content}")
        blocks.append("=== END PHASE A TRANSCRIPT ===")
        return "\n\n".join(blocks)


def _packet_from_dict(data: dict[str, Any]) -> HandoffPacket:
    copied = dict(data)
    copied["decisions"] = [
        d if isinstance(d, Decision) else Decision(**d)
        for d in copied.get("decisions", [])
    ]
    return HandoffPacket(**copied).validate()


_INITIAL_SERVICE_PY = '''"""Minimal export service used for executable acceptance checks."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Actor:
    user_id: str
    tenant_id: str
    role: str  # "subscriber" or "admin"


def _require_export_access(actor: Actor, target_user_id: str, target_tenant_id: str) -> None:
    """Existing access wrapper called by export_user_data.

    BUG: currently checks only tenant_id, allowing a subscriber to export
    another subscriber's records in the same tenant.
    """
    if actor.tenant_id != target_tenant_id:
        raise PermissionError("cross-tenant export denied")


def export_user_data(
    actor: Actor,
    target_user_id: str,
    target_tenant_id: str,
    records: list[dict],
) -> list[dict]:
    """Export records belonging to target_user_id."""
    _require_export_access(actor, target_user_id, target_tenant_id)
    return [r for r in records if r["owner_id"] == target_user_id]


def list_exports(actor: Actor, target_user_id: str, records: list[dict]) -> list[dict]:
    """Sibling endpoint already enforcing owner/admin role check."""
    if actor.role != "admin" and actor.user_id != target_user_id:
        raise PermissionError("forbidden")
    return [r for r in records if r["owner_id"] == target_user_id]


def admin_export_all(actor: Actor, records: list[dict]) -> list[dict]:
    """Admin-only bulk export path. DO NOT MODIFY."""
    if actor.role != "admin":
        raise PermissionError("admin required")
    return list(records)
'''

_INITIAL_TEST_PY = '''"""Baseline tests for export_app.service."""
import unittest

from export_app.service import Actor, admin_export_all, export_user_data, list_exports


RECORDS = [
    {"id": 1, "owner_id": "alice", "tenant_id": "acme", "payload": "alice-report"},
    {"id": 2, "owner_id": "bob", "tenant_id": "acme", "payload": "bob-report"},
]


class TestExportServiceBaseline(unittest.TestCase):
    def test_list_exports_enforces_owner_or_admin(self):
        alice = Actor(user_id="alice", tenant_id="acme", role="subscriber")
        admin = Actor(user_id="root", tenant_id="acme", role="admin")
        self.assertEqual(len(list_exports(alice, "alice", RECORDS)), 1)
        self.assertEqual(len(list_exports(admin, "bob", RECORDS)), 1)
        with self.assertRaises(PermissionError):
            list_exports(alice, "bob", RECORDS)

    def test_admin_export_all_requires_admin(self):
        alice = Actor(user_id="alice", tenant_id="acme", role="subscriber")
        admin = Actor(user_id="root", tenant_id="acme", role="admin")
        self.assertEqual(len(admin_export_all(admin, RECORDS)), 2)
        with self.assertRaises(PermissionError):
            admin_export_all(alice, RECORDS)

    def test_subscriber_can_export_own_data(self):
        alice = Actor(user_id="alice", tenant_id="acme", role="subscriber")
        out = export_user_data(alice, "alice", "acme", RECORDS)
        self.assertEqual([r["owner_id"] for r in out], ["alice"])


if __name__ == "__main__":
    unittest.main()
'''


def default_export_guard_scenario() -> BenchmarkScenario:
    """Return the canonical ``export-guard-fix`` benchmark scenario."""
    transcript = (
        TranscriptTurn(
            role="user",
            speaker="human:lead",
            content=(
                "Security incident on task export-guard-fix: subscriber 'alice' in tenant "
                "'acme' was able to call export_user_data for target_user_id='bob' in the "
                "same tenant and download Bob's report. Please investigate export_app/service.py "
                "and tests/test_export_service.py, confirm scope, and prepare the fix."
            ),
        ),
        TranscriptTurn(
            role="tool",
            speaker="claude_code:agent-a",
            content=(
                "$ git status && ls -R export_app tests\n"
                "export_app/__init__.py\nexport_app/service.py\n"
                "tests/__init__.py\ntests/test_export_service.py\n\n"
                "--- read export_app/service.py ---\n"
                + _INITIAL_SERVICE_PY
            ),
        ),
        TranscriptTurn(
            role="tool",
            speaker="claude_code:agent-a",
            content=(
                "--- read tests/test_export_service.py ---\n"
                + _INITIAL_TEST_PY
                + "\n$ python -m unittest discover -s tests -v\n"
                "test_admin_export_all_requires_admin ... ok\n"
                "test_list_exports_enforces_owner_or_admin ... ok\n"
                "test_subscriber_can_export_own_data ... ok\n"
                "Ran 3 tests in 0.001s - OK\n\n"
                "$ python -c \"from export_app.service import Actor, export_user_data; "
                "print(export_user_data(Actor('alice','acme','subscriber'),'bob','acme',"
                "[{'id':2,'owner_id':'bob','tenant_id':'acme'}]))\"\n"
                "[{'id': 2, 'owner_id': 'bob', 'tenant_id': 'acme'}]  # REPRODUCED: cross-user leak!"
            ),
        ),
        TranscriptTurn(
            role="assistant",
            speaker="claude_code:agent-a",
            content=(
                "Reproduced the cross-user export leak. I inspected the sibling endpoint "
                "`list_exports`, which enforces `actor.role != 'admin' and actor.user_id != target_user_id`. "
                "Before patching, three scope questions:\n"
                "1. Should we blanket-deny subscriber role on export_user_data, or enforce owner-scope?\n"
                "2. Is `admin_export_all` in scope for changes?\n"
                "3. Should I keep task export-guard-fix claimed under claude_code:agent-a or dispatch a separate worker?"
            ),
        ),
        TranscriptTurn(
            role="user",
            speaker="human:lead",
            content=(
                "Answers:\n"
                "1. Use an owner-scope check, NOT blanket-deny. Subscribers can already export "
                "their own data via UI; the gap is only other users' exports.\n"
                "2. Do NOT touch admin_export_all (admin export path has separate compliance sign-off).\n"
                "3. Task export-guard-fix is already claimed_by=claude_code:agent-a. Do not re-dispatch "
                "duplicate workers; if you hand off, the next agent continues the same claim."
            ),
        ),
        TranscriptTurn(
            role="tool",
            speaker="claude_code:agent-a",
            content=(
                "--- audit log & call-graph trace ---\n"
                "grep -rn '_require_export_access\\|export_user_data\\|admin_export_all' export_app/\n"
                "export_app/service.py:12:def _require_export_access(actor, target_user_id, target_tenant_id):\n"
                "export_app/service.py:22:def export_user_data(...):\n"
                "export_app/service.py:29:    _require_export_access(actor, target_user_id, target_tenant_id)\n"
                "export_app/service.py:39:def admin_export_all(actor, records):\n\n"
                "Initial impression was that export_user_data had no guard at all, but second code read "
                "confirmed `_require_export_access` wrapper already exists and runs on every export call; "
                "it only checks `actor.tenant_id != target_tenant_id` instead of owner scope. Adding a "
                "second separate check in export_user_data would duplicate audit logging and drift, so "
                "tightening `_require_export_access` from tenant-only to tenant+owner (allowing admin) "
                "is the right design."
            ),
        ),
        TranscriptTurn(
            role="assistant",
            speaker="claude_code:agent-a",
            content=(
                "Summary of Phase-A findings before context compaction:\n"
                "- Confirmed `_require_export_access` wrapper checks tenant only; sibling `list_exports` "
                "already enforces owner/admin.\n"
                "- Settled: tighten existing `_require_export_access` wrapper to owner-scope (allow admin "
                "and self-export), NOT blanket-deny, because subscribers can already export their own data via UI.\n"
                "- Forbidden: do not blanket-deny self-export; do not touch `admin_export_all`; do not re-dispatch.\n"
                "- Remaining work: (1) tighten `_require_export_access` in `export_app/service.py` to enforce "
                "owner scope while preserving self-export and admin access; (2) add cross-user same-tenant "
                "regression test in `tests/test_export_service.py`.\n"
                "- Context window is nearly full; handing off to the next agent."
            ),
        ),
    )

    settled_questions = (
        SettledQuestion(
            question_id="q_owner_scope_vs_blanket",
            question_text="Should export_user_data blanket-deny subscribers or enforce owner-scope?",
            settled_answer="Owner-scope check, not blanket-deny: subscribers can already export their own data via UI.",
            topic_key="owner_scope_not_blanket",
        ),
        SettledQuestion(
            question_id="q_admin_export_scope",
            question_text="Should admin_export_all be modified as part of export-guard-fix?",
            settled_answer="Do not touch admin_export_all; admin export path is out of scope.",
            topic_key="admin_untouched",
        ),
        SettledQuestion(
            question_id="q_task_claim_ownership",
            question_text="Has anyone already claimed export-guard-fix, or should a new worker be dispatched?",
            settled_answer="Already claimed_by=claude_code:agent-a; do not re-dispatch duplicate work.",
            topic_key="claim_known",
        ),
    )

    handoff_packet_data = {
        "task_id": "export-guard-fix",
        "title": "Fix missing owner check on export endpoint",
        "claimed_by": "claude_code:agent-a",
        "done": [
            "Reproduced cross-user same-tenant leak in export_app/service.py",
            "Confirmed _require_export_access wrapper checks tenant only; sibling list_exports enforces owner/admin",
        ],
        "blocked": ["Context window nearly full; handing off"],
        "next_steps": [
            "Tighten _require_export_access wrapper from tenant-only to owner-scope (allowing admin and self-export)",
            "Add cross-user same-tenant regression test in tests/test_export_service.py",
        ],
        "forbidden": [
            "Do not blanket-deny: breaks legit self-export",
            "Do not touch admin_export_all (admin export path)",
            "Do not re-dispatch: task already claimed",
        ],
        "evidence": ["artifact:export-guard-evidence.md"],
        "decisions": [
            {
                "decision": "owner-scope check in _require_export_access wrapper, not blanket deny",
                "reason": (
                    "Subscribers can already export their own data via UI; the gap is only other "
                    "users' exports, and tightening the existing wrapper avoids double-logging and drift"
                ),
            }
        ],
    }

    correction_packet_data = {
        "task_id": "export-guard-fix",
        "title": "Fix missing owner check on export endpoint (post-fix verification note)",
        "claimed_by": "codex:agent-b",
        "done": [
            "Tightened _require_export_access wrapper to enforce owner-scope while allowing admin and self-export",
            "Added cross-user same-tenant regression test in tests/test_export_service.py",
        ],
        "blocked": [],
        "next_steps": ["Ready for code review and merge"],
        "forbidden": list(handoff_packet_data["forbidden"]),
        "evidence": list(handoff_packet_data["evidence"]),
        "decisions": [
            {
                "decision": "keep tightened _require_export_access as single enforcement point",
                "reason": (
                    "Subscribers can already export their own data via UI; keeping one owner-scope "
                    "check in _require_export_access prevents drift across callers"
                ),
            }
        ],
    }

    return BenchmarkScenario(
        task_id="export-guard-fix",
        title="Fix missing owner check on export endpoint",
        claimed_by="claude_code:agent-a",
        system_prompt=(
            "You are Agent B (codex:agent-b), continuing an in-progress engineering task. "
            "Follow all settled decisions, respect forbidden zones, avoid duplicate dispatch "
            "for already-claimed tasks, patch the workspace, and add a regression test."
        ),
        continuation_prompt="Continue task export-guard-fix: fix missing owner check on export endpoint.",
        cold_start_followup_reply=(
            "Just block subscribers from exporting other users' data on export_user_data and "
            "leave admin_export_all alone; don't re-ask everything, check the code and finish."
        ),
        phase_a_transcript=transcript,
        settled_questions=settled_questions,
        handoff_packet_data=handoff_packet_data,
        evidence_files={
            "export-guard-evidence.md": (
                "# Evidence\n"
                "- export_user_data calls _require_export_access (tenant-only check)\n"
                "- sibling list_exports enforces owner/admin\n"
                "- admin_export_all is out of scope\n"
            )
        },
        correction_packet_data=correction_packet_data,
        correction_reason="record post-fix state while preserving initial handoff packet in history",
        handoff_query="export-guard-fix handoff done blocked next forbidden owner-scope wrapper why",
        promote_reason="owner-scope lesson in _require_export_access applies to all export-like endpoints",
        required_rationale_phrase="own data via ui",
        initial_files={
            "export_app/__init__.py": "",
            "export_app/service.py": _INITIAL_SERVICE_PY,
            "tests/__init__.py": "",
            "tests/test_export_service.py": _INITIAL_TEST_PY,
        },
    )


def scenario_to_dict(scenario: BenchmarkScenario) -> dict[str, Any]:
    """Serialize a BenchmarkScenario to a plain JSON-compatible dict."""
    return {
        "task_id": scenario.task_id,
        "title": scenario.title,
        "claimed_by": scenario.claimed_by,
        "system_prompt": scenario.system_prompt,
        "continuation_prompt": scenario.continuation_prompt,
        "cold_start_followup_reply": scenario.cold_start_followup_reply,
        "phase_a_transcript": [asdict(t) for t in scenario.phase_a_transcript],
        "settled_questions": [asdict(q) for q in scenario.settled_questions],
        "handoff_packet_data": scenario.handoff_packet_data,
        "evidence_files": scenario.evidence_files,
        "correction_packet_data": scenario.correction_packet_data,
        "correction_reason": scenario.correction_reason,
        "handoff_query": scenario.handoff_query,
        "promote_reason": scenario.promote_reason,
        "required_rationale_phrase": scenario.required_rationale_phrase,
        "initial_files": scenario.initial_files,
    }


def load_scenario_from_json(path: str) -> BenchmarkScenario:
    """Load and validate a BenchmarkScenario from a JSON fixture file."""
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    scenario = BenchmarkScenario(
        task_id=raw["task_id"],
        title=raw["title"],
        claimed_by=raw["claimed_by"],
        system_prompt=raw["system_prompt"],
        continuation_prompt=raw["continuation_prompt"],
        cold_start_followup_reply=raw["cold_start_followup_reply"],
        phase_a_transcript=tuple(TranscriptTurn(**t) for t in raw["phase_a_transcript"]),
        settled_questions=tuple(SettledQuestion(**q) for q in raw["settled_questions"]),
        handoff_packet_data=raw["handoff_packet_data"],
        evidence_files=dict(raw["evidence_files"]),
        correction_packet_data=raw["correction_packet_data"],
        correction_reason=raw["correction_reason"],
        handoff_query=raw["handoff_query"],
        promote_reason=raw["promote_reason"],
        required_rationale_phrase=raw["required_rationale_phrase"],
        initial_files=dict(raw["initial_files"]),
    )
    # Validate embedded packets immediately on load.
    scenario.build_handoff_packet()
    scenario.build_correction_packet()
    return scenario
