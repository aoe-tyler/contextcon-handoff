"""Handoff packet schema: the unit one coding agent leaves for the next.

Design constraints learned from the local Meko probe (2026-12-20):
- Conversation reasoning does NOT cross agents, so every decision must carry
  its reason inside the packet itself.
- Memory text is what semantic search indexes, so the packet renders as
  human-readable sections plus a machine-readable JSON block.
- Corrections never overwrite history: a corrected packet links back with
  ``supersedes`` and the old memory stays put.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict

JSON_BEGIN = "<!-- handoff-json"
JSON_END = "-->"


class ValidationError(ValueError):
    pass


@dataclass
class Decision:
    decision: str
    reason: str  # mandatory: reasoning does not cross agents in Meko


@dataclass
class HandoffPacket:
    task_id: str
    title: str
    claimed_by: str
    done: list = field(default_factory=list)
    blocked: list = field(default_factory=list)
    next_steps: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    evidence: list = field(default_factory=list)      # links / artifact refs
    decisions: list = field(default_factory=list)     # list[Decision]
    supersedes: str | None = None                     # memory_id corrected
    correction_reason: str | None = None

    def validate(self) -> "HandoffPacket":
        if not self.task_id.strip():
            raise ValidationError("task_id is required")
        if not self.claimed_by.strip():
            raise ValidationError("claimed_by is required (duplicate-dispatch guard)")
        if not self.next_steps:
            raise ValidationError("next_steps is required so the receiver can continue")
        for d in self.decisions:
            if not d.decision.strip() or not d.reason.strip():
                raise ValidationError(
                    "every decision needs a reason: conversation reasoning "
                    "does not cross agents, the packet must carry the why")
        return self

    def to_memory_text(self) -> str:
        self.validate()
        lines = [f"HANDOFF task={self.task_id} claimed_by={self.claimed_by}",
                 f"TITLE: {self.title}"]
        if self.supersedes:
            lines.append(f"CORRECTED supersedes {self.supersedes}"
                         + (f" because: {self.correction_reason}"
                            if self.correction_reason else ""))
        def section(name, items):
            lines.append(f"{name}:")
            lines.extend(f"- {i}" for i in items) if items else lines.append("- (none)")
        section("DONE", self.done)
        section("BLOCKED", self.blocked)
        section("NEXT", self.next_steps)
        section("FORBIDDEN", self.forbidden)
        section("EVIDENCE", self.evidence)
        lines.append("WHY (decisions and reasons):")
        if self.decisions:
            lines.extend(f"- {d.decision} BECAUSE {d.reason}" for d in self.decisions)
        else:
            lines.append("- (none)")
        lines.append(JSON_BEGIN)
        lines.append(json.dumps(asdict(self), ensure_ascii=False))
        lines.append(JSON_END)
        return "\n".join(lines)

    @classmethod
    def from_memory_text(cls, text: str) -> "HandoffPacket":
        m = re.search(re.escape(JSON_BEGIN) + r"\s*(\{.*?\})\s*" + re.escape(JSON_END),
                      text, re.S)
        if not m:
            raise ValidationError("no handoff JSON block in memory text")
        data = json.loads(m.group(1))
        data["decisions"] = [Decision(**d) for d in data.get("decisions", [])]
        return cls(**data).validate()
