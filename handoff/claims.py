"""Recognize stored task claims and validate handoff correction history."""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass

from .schema import HandoffPacket, JSON_BEGIN, JSON_END, ValidationError


class DuplicateClaimError(RuntimeError):
    def __init__(self, task_id: str, *, audit_recorded: bool):
        self.task_id = task_id
        self.audit_recorded = audit_recorded
        audit = "" if audit_recorded else " (audit write failed)"
        super().__init__(f"Task {task_id!r} is already claimed{audit}")


class InvalidCorrectionError(ValidationError):
    pass


@dataclass(frozen=True)
class Claim:
    claimed_by: str
    memory_id: str | None
    packet: HandoffPacket | None = None


def matching_claim(row: dict, task_id: str, datapack_id: str) -> Claim | None:
    """Match protocol memory records by the full task ID."""
    if row.get("datapack_id", datapack_id) != datapack_id:
        return None
    memory_id = row.get("id") or row.get("memory_id")
    if not isinstance(memory_id, str) or not memory_id.strip():
        memory_id = None
    body = row.get("memory") or row.get("data") or row.get("text")
    if not isinstance(body, str):
        return None

    if body.startswith("CLAIM "):
        try:
            claim = json.loads(body.removeprefix("CLAIM "))
        except ValueError:
            return None
        if (isinstance(claim, dict) and claim.keys() == {"task_id", "claimed_by"}
                and claim["task_id"] == task_id):
            owner = claim["claimed_by"]
            if isinstance(owner, str) and owner.strip():
                return Claim(owner, memory_id)
        return None

    if not body.startswith("HANDOFF task="):
        return None
    _, marker, block = body.replace("\r\n", "\n").rpartition(f"\n{JSON_BEGIN}\n")
    if not marker or not block.rstrip().endswith(JSON_END):
        return None
    try:
        packet = HandoffPacket.from_memory_text(marker + block)
    except (ValueError, TypeError, AttributeError):
        return None
    header = f"HANDOFF task={packet.task_id} claimed_by={packet.claimed_by}"
    if packet.task_id == task_id and body.startswith((header + "\n", header + "\r\n")):
        return Claim(packet.claimed_by, memory_id, packet)
    return None


def validate_correction_fields(memory_id: str | None, reason: str | None) -> str:
    if not isinstance(memory_id, str) or not memory_id.strip():
        raise InvalidCorrectionError("A correction requires a superseded memory ID")
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidCorrectionError("A correction requires a reason")
    return memory_id


def validate_correction_target(memory_id: str, claims: Iterable[Claim]) -> None:
    """Walk the visible chain from its proposed head to its root."""
    history: dict[str, HandoffPacket] = {}
    for claim in claims:
        if claim.packet is None:
            continue
        if claim.memory_id is None:
            raise InvalidCorrectionError("The handoff history has a packet without a memory ID")
        previous = history.setdefault(claim.memory_id, claim.packet)
        if previous != claim.packet:
            raise InvalidCorrectionError("Conflicting packets share a memory ID")

    if memory_id not in history:
        raise InvalidCorrectionError("Superseded memory must be a visible handoff for this task")
    ancestor = memory_id
    while ancestor:
        packet = history.pop(ancestor, None)
        if packet is None:
            raise InvalidCorrectionError("The visible handoff chain has a missing or repeated link")
        ancestor = packet.supersedes
        if ancestor is not None and not isinstance(ancestor, str):
            raise InvalidCorrectionError("The visible handoff chain has an invalid link")
    if history:
        raise InvalidCorrectionError("Superseded memory must be the head of a single visible chain")
